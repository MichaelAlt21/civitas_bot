"""Discord commands for the Chief Justice and court docket."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from functools import partial

import discord
from discord import app_commands

from civitas.app.citizens import AccessDeniedReason, CitizenshipAccessError
from civitas.app.court import COURT_REASON_MAX_LENGTH, CourtError, CourtNomination, CourtService
from civitas.app.court_appeals import FILING_PERIOD
from civitas.app.court_cases import (
    ACT_DECISION_REASON_MAX_LENGTH,
    CASE_MAX_PAGE,
    CASE_PAGE_SIZE,
    CASE_STATEMENT_MAX_LENGTH,
    CLOSURE_REASON_MAX_LENGTH,
    AdministrativeDecision,
    AdministrativeOutcome,
    AppealStatus,
    CaseKind,
    CaseSummary,
    CourtCase,
    CourtCaseError,
    CourtCaseErrorReason,
    CourtCaseService,
    MeritsDecision,
    MeritsOutcome,
)
from civitas.app.law import ActKind
from civitas.domain.court_sanctions import ARTICLE_MAX_LENGTH, CUSTODY_RANGE, FINE_RANGE, CourtSentence, SanctionTerm

from .history import screen
from .controls import Actions, Field, Form, confirm_action, show_prompt
from .panel import defer_reply
from .hearing import hearing_picker, sentence_editor
from .menu_forms import form_button
from .graphics import cards_enabled, ruling
from .portraits import can_attach, portraits
from .localization import command_description, message
from .responses import send_private_lines
from .roles import safe_assignable_role, set_member_role

logger = logging.getLogger(__name__)
_CUSTODY_ROLE_INTERVAL_SECONDS = 30


async def _reconcile_custody_role(
    client: discord.Client, service: CourtCaseService, guild_id: int, role_id: int,
) -> None:
    guild = client.get_guild(guild_id)
    if guild is None or guild.unavailable:
        return
    role = safe_assignable_role(guild, role_id)
    if role is None:
        logger.warning("Проверьте иерархию и права роли игрового заключения")
        return
    assignments = await service.custody_role_assignments()
    for member in role.members:
        assignments.setdefault(member.id, False)
    for user_id, present in assignments.items():
        try:
            await set_member_role(guild, role, user_id, present=present, reason="Civitas in-game custody sync")
        except discord.HTTPException as error:
            logger.warning("Не удалось синхронизировать роль игрового заключения (HTTP %s)", error.status)


@asynccontextmanager
async def run_custody_role_sync(
    client: discord.Client, service: CourtCaseService | None, *,
    guild_id: int, get_role_id: Callable[[], Awaitable[int | None]],
) -> AsyncIterator[None]:
    if service is None:
        yield
        return

    async def run() -> None:
        await client.wait_until_ready()
        while not client.is_closed():
            try:
                role_id = await get_role_id()
                if role_id is not None:
                    await _reconcile_custody_role(client, service, guild_id, role_id)
            except Exception as error:
                logger.warning("Сверка роли игрового заключения завершилась ошибкой (%s)", type(error).__name__)
            await asyncio.sleep(_CUSTODY_ROLE_INTERVAL_SECONDS)

    task = asyncio.create_task(run())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@asynccontextmanager
async def _court_response(
    interaction: discord.Interaction, *, reason_limit: int = ACT_DECISION_REASON_MAX_LENGTH,
) -> AsyncIterator[None]:
    await defer_reply(interaction)
    locale = interaction.locale
    try:
        yield
    except CitizenshipAccessError as error:
        await send_private_lines(interaction, message(locale, f"access.{error.reason.value}"))
    except CourtError as error:
        await send_private_lines(
            interaction, message(locale, f"court.error.{error.reason.value}", limit=str(COURT_REASON_MAX_LENGTH)),
        )
    except CourtCaseError as error:
        await send_private_lines(interaction, message(
            locale, f"court.case.error.{error.reason.value}", limit=str(CASE_STATEMENT_MAX_LENGTH),
            reason_limit=str(reason_limit),
        ))


def _require_guild(interaction: discord.Interaction, guild_scope: discord.Object) -> None:
    if interaction.guild_id != guild_scope.id:
        raise CitizenshipAccessError(AccessDeniedReason.WRONG_GUILD)


def _nomination_details(locale: discord.Locale, nomination: CourtNomination) -> list[str]:
    lines = [
        message(locale, "court.nomination", id=str(nomination.id), candidate=f"<@{nomination.candidate_user_id}>"),
        message(locale, "court.approvals", count=str(nomination.approval_count)),
    ]
    if nomination.starts_at is not None and nomination.ends_at is not None:
        lines.append(message(
            locale, "court.term", start=discord.utils.format_dt(nomination.starts_at, style="f"),
            end=discord.utils.format_dt(nomination.removed_at or nomination.ends_at, style="f"),
        ))
    if nomination.removed_at is not None:
        lines.append(message(locale, "court.term.ended_early"))
    return lines


def _revision_number(locale: discord.Locale, act_kind: ActKind | None, revision_id: int) -> str:
    label = "court.case.decree" if act_kind is ActKind.DECREE else "court.case.law"
    return message(locale, label, id=str(revision_id))


def _case_summary(locale: discord.Locale, record: CourtCase | CaseSummary) -> str:
    kind = message(locale, f"court.case.kind.{record.kind.value.lower()}")
    parts = [message(locale, "court.case.summary", id=str(record.id), kind=kind)]
    if record.law_revision_id is not None:
        parts.append(_revision_number(locale, record.act_kind, record.law_revision_id))
    if record.administrative_outcome is not None:
        parts.append(message(locale, f"court.case.outcome.{record.administrative_outcome.value.lower()}"))
    if record.merits_outcome is not None:
        parts.append(message(locale, f"court.case.merits.{record.merits_outcome.value.lower()}"))
    if record.paused:
        parts.append(message(locale, "court.case.error.paused"))
    if record.appeal_status:
        parts.append(_appeal_label(locale, record.appeal_status))
    if record.closed_at is not None:
        parts.append(message(locale, "court.case.closed", date=discord.utils.format_dt(record.closed_at, style="f")))
    elif record.hearing_at is not None:
        parts.append(message(locale, "court.case.hearing", date=discord.utils.format_dt(record.hearing_at, style="f")))
    else:
        parts.append(message(locale, "court.case.no_hearing"))
    return " · ".join(parts)


def _case_label(locale, record):
    kind = message(locale, f"court.case.kind.{record.kind.value.lower()}")
    return f"#{record.id} · {kind}" + (" · " + message(locale, "operator.closed") if record.closed_at else "")


def add_operator_cases(admin: app_commands.Group, service: CourtCaseService) -> None:
    """Keep the operator workflow independent of access to private statements."""
    @admin.command(name="cases", description=command_description("admin.cases"))
    @app_commands.describe(page=command_description("court.case.page"))
    @screen
    async def pending(interaction: discord.Interaction, page: app_commands.Range[int, 1, CASE_MAX_PAGE] = 1) -> None:
        async with _court_response(interaction):
            records = await service.operator_cases(interaction.guild_id, interaction.user.id, page=page)
            locale = interaction.locale
            view = Actions(interaction)
            view.select("ui.choose_case", ((r.id, _case_label(locale, r)) for r in records), details,
                        descriptions={r.id: r.filed_at.strftime("%Y-%m-%d %H:%M UTC") for r in records})
            view.pages(pending.callback, page, len(records) == CASE_PAGE_SIZE and page < CASE_MAX_PAGE)
            view.button("ui.refresh", partial(pending.callback, page=page))
            title = message(locale, "operator.pending" if records else "operator.empty", page=str(page))
            await send_private_lines(interaction, title, *(_case_summary(locale, r) for r in records), view=view)

    @screen
    async def details(interaction: discord.Interaction, case_id: int) -> None:
        async with _court_response(interaction):
            case = await service.operator_case(interaction.guild_id, interaction.user.id, case_id)
            locale = interaction.locale
            view = Actions(interaction)
            view.form("operator.close", partial(review, hearing=case.hearing_at), case_id,
                      Field("operator.reason", CLOSURE_REASON_MAX_LENGTH), style=discord.ButtonStyle.danger)
            view.button("desk.cases", pending.callback)
            await send_private_lines(
                interaction, _case_summary(locale, case),
                message(locale, "operator.filed", date=discord.utils.format_dt(case.filed_at, style="f")),
                message(locale, "operator.warning"), view=view,
            )

    async def review(click, case_id, reason, *, hearing):
        async def commit(request):
            async with _court_response(request, reason_limit=CLOSURE_REASON_MAX_LENGTH):
                await service.close_case(request.guild_id, request.user.id, case_id,
                                         reason=reason, expected_hearing_at=hearing)
                # A closed case can no longer be opened in the active queue.
                if request.extras.get("trail"):
                    request.extras["trail"] = request.extras["trail"][:-1]
                view = Actions(request)
                view.button("desk.cases", pending.callback)
                await send_private_lines(request, message(request.locale, "operator.done", id=str(case_id)), view=view)

        prompt = message(click.locale, "operator.confirm", id=str(case_id), reason=_escaped_text_parts(reason)[0])
        await confirm_action(click, prompt, commit)


def _escaped_text_parts(value: str) -> list[str]:
    # Split before escaping so each part remains within the Discord message limit.
    return [
        discord.utils.escape_mentions(discord.utils.escape_markdown(value[start:start + 900], ignore_links=False))
        for start in range(0, len(value), 900)
    ]


def _decision_row(locale: discord.Locale, decision: AdministrativeDecision) -> str:
    return message(
        locale, "court.case.decision.row", id=str(decision.case_id),
        revision=_revision_number(locale, decision.act_kind, decision.revision_id),
        date=discord.utils.format_dt(decision.decided_at, style="f"),
    )


def _appeal_label(locale: discord.Locale, status: AppealStatus) -> str:
    return message(locale, f"court.ruling.{status.value.lower()}")


def _decision_details(locale: discord.Locale, decision: AdministrativeDecision | MeritsDecision, symbol="₵") -> list[str]:
    if isinstance(decision, MeritsDecision):
        parts = [
            message(locale, "court.case.summary", id=str(decision.case_id),
                    kind=message(locale, f"court.case.kind.{decision.kind.value.lower()}")),
            message(locale, f"court.case.merits.{decision.outcome.value.lower()}"),
        ]
        if decision.revision_id is not None:
            parts.append(_revision_number(locale, ActKind.LAW, decision.revision_id))
        if decision.sentence is not None:
            sentence = decision.sentence
            article = _escaped_text_parts(sentence.article)[0]
            if sentence.fine is not None:
                fine = sentence.fine
                parts.append(message(
                    locale, "court.case.decision.fine", amount=str(fine.value), article=article, symbol=symbol,
                    minimum=str(fine.article_minimum), maximum=str(fine.article_maximum),
                ))
            if sentence.custody is not None:
                custody = sentence.custody
                until = decision.decided_at + timedelta(hours=custody.value)
                parts.append(message(
                    locale, "court.case.decision.custody", hours=str(custody.value), article=article,
                    minimum=str(custody.article_minimum), maximum=str(custody.article_maximum),
                    until=discord.utils.format_dt(until, style="f"),
                ))
        parts.append(message(locale, "court.case.decision.reason"))
        parts.extend(_escaped_text_parts(decision.reason))
        return parts
    parts = [
        _decision_row(locale, decision),
        message(locale, f"court.case.outcome.{decision.outcome.value.lower()}"),
    ]
    if decision.outcome is AdministrativeOutcome.GRANTED:
        parts.append(message(locale, f"court.case.decision.granted.{decision.act_kind.value.lower()}"))
    parts.append(message(locale, "court.case.decision.reason"))
    parts.extend(_escaped_text_parts(decision.reason))
    return parts


def _choice(key: str, value: str) -> app_commands.Choice[str]:
    return app_commands.Choice(name=app_commands.locale_str(message(None, key), key=key), value=value)


def _sanction_term(value: int | None, minimum: int | None, maximum: int | None) -> SanctionTerm | None:
    if value is None and minimum is None and maximum is None:
        return None
    if value is None or minimum is None or maximum is None:
        raise CourtCaseError(CourtCaseErrorReason.INVALID_SENTENCE)
    return SanctionTerm(value, minimum, maximum)


def _respondent_id(member: discord.Member, guild_scope: discord.Object) -> int:
    if member.bot or member.guild.id != guild_scope.id:
        raise CourtCaseError(CourtCaseErrorReason.INVALID_PARTIES)
    return member.id


async def _ruling_artwork(interaction, service, result, symbol, *, case_view=None):
    if not can_attach(interaction):
        return None
    locale = interaction.locale
    case_id = result.case_id
    record, readable = case_view or await service.case(interaction.guild_id, interaction.user.id, case_id)
    judge_id = await service.ruling_judge(interaction.guild_id, case_id)
    # Only request names for parties already visible to this viewer. Never render the filing.
    left = right = None
    if readable and isinstance(record, CourtCase):
        left = None if record.for_state else record.filer_user_id
        right = None if record.against_state else record.respondent_user_id
    people = await portraits(interaction, [judge_id, left, right], photos=False)

    def name(uid):
        return people[uid].name if uid in people else message(locale, "card.unknown")

    administrative = isinstance(result, AdministrativeDecision)
    prefix = "outcome" if administrative else "merits"
    title = message(locale, f"court.case.{prefix}.{result.outcome.value.lower()}")
    kind = message(locale, f"card.{record.kind.value.lower()}")
    rows = [(message(locale, "card.judge"), name(judge_id))]
    if record.appeal_status:
        rows.insert(0, (message(locale, "card.original"), title))
        title = _appeal_label(locale, record.appeal_status)
    if readable and isinstance(record, CourtCase):
        first = message(locale, "card.state") if record.for_state else name(left)
        if administrative:
            rows.append((message(locale, "card.filer"), first))
        else:
            second = message(locale, "card.state") if record.against_state else name(right)
            labels = ("charge", "accused") if record.kind is CaseKind.CRIMINAL else ("plaintiff", "respondent")
            rows.extend(((message(locale, "card." + labels[0]), first), (message(locale, "card." + labels[1]), second)))
    else:
        rows.append((message(locale, "card.parties"), message(locale, "card.private")))
    if result.revision_id is not None:
        rows.append((message(locale, "card.act"), _revision_number(
            locale, result.act_kind if administrative else ActKind.LAW, result.revision_id,
        )))
    rows.append((message(locale, "art.reason"), result.reason))
    if isinstance(result, MeritsDecision) and result.sentence:
        sentence = result.sentence
        rows.append((message(locale, "card.article"), sentence.article))
        if sentence.fine:
            rows.append((message(locale, "card.fine"), f"{sentence.fine.value} {symbol}"))
        if sentence.custody:
            rows.append((message(locale, "card.custody"), f"{sentence.custody.value} {message(locale, 'card.hours')}"))
    when = result.decided_at.astimezone(UTC).strftime("%d.%m.%Y   %H:%M UTC")
    return partial(ruling, locale, case_id, title, kind, when, rows)


def _add_case_commands(tree: app_commands.CommandTree, court: app_commands.Group, guild_scope: discord.Object,
                       service: CourtCaseService, currency_symbol: str) -> None:
    cases = app_commands.Group(name="case", description=command_description("court.case"))

    def links(interaction, case_id):
        view = Actions(interaction)
        view.button("ui.show_case", partial(show.callback, case_id=case_id))
        view.button("ui.cases", list_cases.callback)
        return view

    async def send_decision(interaction, result):
        case_id = result.case_id
        record, readable, is_judge = await service.case_access(interaction.guild_id, interaction.user.id, case_id)
        status = record.appeal_status
        locale = interaction.locale
        details = _decision_details(locale, result, currency_symbol)
        view = links(interaction, case_id)
        if isinstance(result, AdministrativeDecision) and result.outcome == AdministrativeOutcome.GRANTED:
            registry = tree.get_command(result.act_kind.value.lower(), guild=guild_scope)
            if isinstance(registry, app_commands.Group):
                code = await service.correction_code(interaction.guild_id, interaction.user.id, result)
                if code:
                    details.append(message(locale, "court.correct_hint", code=code, id=case_id))
                    form_button(view, "court.correct", registry.get_command("register"),
                                code=code, correction_case_id=case_id)
        if (isinstance(result, MeritsDecision) and result.sentence and result.sentence.fine
                and isinstance(record, CourtCase) and record.respondent_user_id == interaction.user.id):
            view.button("ui.fine_status", partial(fine_status.callback, case_id=case_id))
        appeal = court.get_command("appeal")
        if status:
            details.insert(0, f"**{_appeal_label(locale, status)}** · {message(locale, 'court.ruling.original')}")
            if isinstance(appeal, app_commands.Group):
                view.button("ui.appeal", partial(appeal.get_command("show").callback, case_id=case_id))
        elif isinstance(appeal, app_commands.Group):
            deadline = result.decided_at + FILING_PERIOD
            if datetime.now(UTC) > deadline:
                details.insert(0, message(locale, "court.ruling.expired"))
            else:
                details.insert(0, message(locale, "court.ruling.deadline", date=discord.utils.format_dt(deadline, "f")))
                if readable and not is_judge:
                    view.confirm("ui.file", message(locale, "ui.file_prompt", id=str(case_id)),
                                 partial(appeal.get_command("file").callback, case_id=case_id))
        await send_private_lines(
            interaction, *details, view=view, title=message(locale, "art.verdict"),
            draw=await _ruling_artwork(interaction, service, result, currency_symbol, case_view=(record, readable)),
        )

    async def choose_respondent(click):
        view = Actions(click)
        users = discord.ui.UserSelect(placeholder=message(click.locale, "ui.respondent"))

        async def selected(pick):
            respondent = users.values[0]
            if not isinstance(respondent, discord.Member) or respondent.bot:
                await show_prompt(pick, message(pick.locale, "court.case.error.invalid_parties"))
                return
            title = message(pick.locale, "ui.civil")
            await pick.response.send_modal(Form(
                pick, title, (Field("ui.statement", CASE_STATEMENT_MAX_LENGTH, paragraph=True),),
                partial(civil.callback, respondent=respondent),
            ))

        users.callback = selected
        view.add_item(users)
        await show_prompt(click, message(click.locale, "ui.respondent"), view=view)

    async def decide(click, case_id, reason, article="", *, outcome, key):
        choice = app_commands.Choice(name=outcome.value, value=outcome.value)
        if outcome is MeritsOutcome.GUILTY:
            async def commit(request, number, grounds, selected_article, *terms):
                await decide_merits.callback(request, number, choice, grounds, selected_article, *terms)

            await sentence_editor(click, case_id, reason, article, commit=commit)
            return
        callback = decide_challenge if isinstance(outcome, AdministrativeOutcome) else decide_merits
        prompt = f"**{message(click.locale, key)} · #{case_id}**\n{discord.utils.escape_markdown(reason)}"
        await confirm_action(click, prompt, partial(callback.callback, case_id=case_id, outcome=choice, reason=reason))

    def judge_buttons(view, record):
        view.button("ui.hearing", partial(hearing_picker, case_id=record.id, schedule=schedule.callback), row=3)
        if record.hearing_at is None or record.hearing_at > datetime.now(UTC) or record.paused:
            return
        outcomes = {
            CaseKind.ADMINISTRATIVE: tuple(AdministrativeOutcome),
            CaseKind.CIVIL: (MeritsOutcome.GRANTED, MeritsOutcome.DENIED),
            CaseKind.CRIMINAL: (MeritsOutcome.GUILTY, MeritsOutcome.ACQUITTED),
        }
        for outcome in outcomes[record.kind]:
            prefix = "court.case.choice.outcome." if record.kind == CaseKind.ADMINISTRATIVE else "ui."
            key = prefix + outcome.value.lower()
            fields = [Field("ui.public_reason", ACT_DECISION_REASON_MAX_LENGTH, paragraph=True)]
            if outcome is MeritsOutcome.GUILTY:
                fields.append(Field("judge.article", ARTICLE_MAX_LENGTH, required=False))
            view.form(key, partial(decide, outcome=outcome, key=key), record.id, *fields)

    @cases.command(name="civil", description=command_description("court.case.civil"))
    @app_commands.describe(
        statement=command_description("court.case.statement"), respondent=command_description("court.case.respondent"),
        for_state=command_description("court.case.for_state"), against_state=command_description("court.case.against_state"),
    )
    async def civil(
        interaction: discord.Interaction, statement: app_commands.Range[str, 1, CASE_STATEMENT_MAX_LENGTH],
        respondent: discord.Member | None = None, for_state: bool = False, against_state: bool = False,
    ) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            record = await service.file_civil(
                interaction.guild_id, interaction.user.id, statement=statement,
                respondent_user_id=_respondent_id(respondent, guild_scope) if respondent is not None else None,
                for_state=for_state,
                against_state=against_state, idempotency_key=str(interaction.id),
            )
            await send_private_lines(
                interaction, _case_summary(interaction.locale, record), view=links(interaction, record.id),
            )

    @cases.command(name="charge", description=command_description("court.case.charge"))
    @app_commands.describe(
        respondent=command_description("court.case.respondent"), law_revision_id=command_description("court.case.law_revision_id"),
        occurred_at=command_description("court.case.occurred_at"), statement=command_description("court.case.statement"),
    )
    async def charge(
        interaction: discord.Interaction, respondent: discord.Member, law_revision_id: app_commands.Range[int, 1],
        occurred_at: str, statement: app_commands.Range[str, 1, CASE_STATEMENT_MAX_LENGTH],
    ) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            record = await service.file_charge(
                interaction.guild_id, interaction.user.id, respondent_user_id=_respondent_id(respondent, guild_scope),
                law_revision_id=law_revision_id, occurred_at=occurred_at, statement=statement,
                idempotency_key=str(interaction.id),
            )
            await send_private_lines(
                interaction, _case_summary(interaction.locale, record), view=links(interaction, record.id),
            )

    @cases.command(name="challenge", description=command_description("court.case.challenge"))
    @app_commands.describe(
        law_revision_id=command_description("court.case.law_revision_id"), statement=command_description("court.case.standing"),
    )
    async def challenge(
        interaction: discord.Interaction, law_revision_id: app_commands.Range[int, 1],
        statement: app_commands.Range[str, 1, CASE_STATEMENT_MAX_LENGTH],
    ) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            record = await service.file_challenge(
                interaction.guild_id, interaction.user.id, law_revision_id=law_revision_id, statement=statement,
                idempotency_key=str(interaction.id),
            )
            await send_private_lines(
                interaction, _case_summary(interaction.locale, record), view=links(interaction, record.id),
            )

    @cases.command(name="challenge_decree", description=command_description("court.case.challenge_decree"))
    @app_commands.describe(
        decree_revision_id=command_description("court.case.decree_revision_id"),
        statement=command_description("court.case.standing"),
    )
    async def challenge_decree(
        interaction: discord.Interaction, decree_revision_id: app_commands.Range[int, 1],
        statement: app_commands.Range[str, 1, CASE_STATEMENT_MAX_LENGTH],
    ) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            record = await service.file_decree_challenge(
                interaction.guild_id, interaction.user.id, decree_revision_id=decree_revision_id,
                statement=statement, idempotency_key=str(interaction.id),
            )
            await send_private_lines(
                interaction, _case_summary(interaction.locale, record), view=links(interaction, record.id),
            )

    @cases.command(name="show", description=command_description("court.case.show"))
    @app_commands.describe(case_id=command_description("court.case.id"))
    @screen
    async def show(interaction: discord.Interaction, case_id: app_commands.Range[int, 1]) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            record, can_view_statement, is_judge = await service.case_access(
                interaction.guild_id, interaction.user.id, case_id,
            )
            parts = [_case_summary(interaction.locale, record)]
            if record.closed_at is not None:
                parts.append(message(interaction.locale, "operator.reason"))
                parts.extend(_escaped_text_parts(record.closure_reason or ""))
            elif cards_enabled(interaction):
                stages = (
                    ("art.filed", True), ("art.scheduled", record.hearing_at is not None),
                    ("art.hearing", record.hearing_at is not None and record.hearing_at <= datetime.now(UTC)),
                    ("art.decided", record.administrative_outcome is not None or record.merits_outcome is not None),
                )
                parts.append("\n".join(
                    ("🟢 " if done else "⚪ ") + message(interaction.locale, key) for key, done in stages
                ))
            if can_view_statement and isinstance(record, CourtCase):
                parts.append(message(interaction.locale, "court.case.statement"))
                parts.extend(_escaped_text_parts(record.statement))
            view = Actions(interaction)
            if record.administrative_outcome is not None or record.merits_outcome is not None:
                view.button("ui.decision", partial(decision.callback, case_id=case_id), style=discord.ButtonStyle.primary)
            elif is_judge and not record.closed_at:
                judge_buttons(view, record)
            if not record.closed_at and record.administrative_outcome is None and record.merits_outcome is None:
                for role in await service.recusal_options(interaction.guild_id, interaction.user.id, case_id):
                    key = "court.recuse_" + role.lower()
                    prompt = f"**{message(interaction.locale, key)}**\n" + message(
                        interaction.locale, "court.recuse_check", id=str(case_id))
                    view.button(key, partial(confirm_action, prompt=prompt, action=partial(
                        recuse.callback, case_id=case_id, role=app_commands.Choice(name=role, value=role),
                    )), row=3)
            view.button("ui.refresh", partial(show.callback, case_id=case_id))
            view.button("ui.cases", list_cases.callback)
            await send_private_lines(interaction, *parts, view=view)

    @cases.command(name="list", description=command_description("court.case.list"))
    @app_commands.describe(page=command_description("court.case.page"))
    @screen
    async def list_cases(interaction: discord.Interaction, page: app_commands.Range[int, 1, CASE_MAX_PAGE] = 1) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            records = await service.list_cases(interaction.guild_id, page=page)
            locale = interaction.locale
            view = Actions(interaction)
            view.select("ui.choose_case", (
                (r.id, _case_label(locale, r)) for r in records
            ), show.callback)
            view.pages(list_cases.callback, page, len(records) == CASE_PAGE_SIZE and page < CASE_MAX_PAGE)
            view.button("ui.civil", choose_respondent, style=discord.ButtonStyle.primary)
            if not records:
                await send_private_lines(interaction, message(locale, "court.case.list.empty", page=str(page)), view=view)
                return
            parts = [message(locale, "court.case.list.title", page=str(page))]
            parts.extend(_case_summary(locale, record) for record in records)
            if len(records) == CASE_PAGE_SIZE and page < CASE_MAX_PAGE:
                parts.append(message(locale, "court.case.list.next", page=str(page + 1)))
            await send_private_lines(interaction, *parts, view=view)

    def add_substitute_commands(role: str) -> None:
        role_name = role.lower()
        @cases.command(name=f"nominate_{role_name}", description=command_description(f"court.case.nominate_{role_name}"))
        @app_commands.describe(
            case_id=command_description("court.case.id"), candidate=command_description("court.candidate"),
        )
        async def nominate_substitute(
            interaction: discord.Interaction, case_id: app_commands.Range[int, 1], candidate: discord.Member,
        ) -> None:
            async with _court_response(interaction):
                _require_guild(interaction, guild_scope)
                proposal_id = await service.propose_case_substitute(
                    interaction.guild_id, interaction.user.id, case_id, _respondent_id(candidate, guild_scope),
                    idempotency_key=str(interaction.id), role=role,
                )
                await send_private_lines(interaction, message(
                    interaction.locale, "court.case.substitute.proposed", proposal_id=str(proposal_id),
                ))

        @cases.command(name=f"approve_{role_name}", description=command_description(f"court.case.approve_{role_name}"))
        @app_commands.describe(proposal_id=command_description("court.case.substitute.proposal_id"))
        async def approve_substitute(interaction: discord.Interaction, proposal_id: app_commands.Range[int, 1]) -> None:
            async with _court_response(interaction):
                _require_guild(interaction, guild_scope)
                confirmed = await service.approve_case_substitute(
                    interaction.guild_id, interaction.user.id, proposal_id, role=role,
                )
                key = f"{role_name}_confirmed" if confirmed else "one_signature"
                await send_private_lines(interaction, message(interaction.locale, f"court.case.substitute.{key}"))

    add_substitute_commands("JUDGE")
    add_substitute_commands("PROSECUTOR")

    @cases.command(name="substitute", description=command_description("court.case.substitute"))
    @app_commands.describe(
        proposal_id=command_description("court.case.substitute.proposal_id"),
        role=command_description("court.case.substitute.role"),
    )
    @app_commands.choices(role=[
        app_commands.Choice(name="Substitute Judge", value="JUDGE"),
        app_commands.Choice(name="State Representative", value="PROSECUTOR"),
    ])
    @screen
    async def substitute_details(
        interaction: discord.Interaction, proposal_id: app_commands.Range[int, 1], role: app_commands.Choice[str],
    ) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            case_id, candidate_id, count = await service.substitute_details(
                interaction.guild_id, interaction.user.id, proposal_id, role=role.value,
            )
            view = Actions(interaction)
            view.button("ui.show_case", partial(show.callback, case_id=case_id))
            details = message(interaction.locale, f"court.case.substitute.details.{role.value.lower()}",
                              case_id=str(case_id), candidate=f"<@{candidate_id}>")
            if count < 2 and await service.can_sign_substitute(
                interaction.guild_id, interaction.user.id, proposal_id, role=role.value,
            ):
                sign = cases.get_command("approve_" + role.value.lower())
                view.confirm("menu.sign", details + "\n" + message(interaction.locale, "court.sign_prompt"),
                             partial(sign.callback, proposal_id=proposal_id))
            await send_private_lines(
                interaction, details, message(interaction.locale, "court.approvals", count=str(count)), view=view,
            )

    @cases.command(name="recuse", description=command_description("court.case.recuse"))
    @app_commands.describe(case_id=command_description("court.case.id"), role=command_description("court.case.recuse_role"))
    @app_commands.choices(role=[
        app_commands.Choice(name="Chief Justice", value="JUDGE"),
        app_commands.Choice(name="Prosecutor", value="PROSECUTOR"),
    ])
    async def recuse(
        interaction: discord.Interaction, case_id: app_commands.Range[int, 1], role: app_commands.Choice[str],
    ) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            await service.recuse(interaction.guild_id, interaction.user.id, case_id, role=role.value)
            await send_private_lines(interaction, message(interaction.locale, "court.case.recused"))

    @cases.command(name="schedule", description=command_description("court.case.schedule"))
    @app_commands.describe(case_id=command_description("court.case.id"), hearing_at=command_description("court.case.hearing_at"))
    async def schedule(interaction: discord.Interaction, case_id: app_commands.Range[int, 1], hearing_at: str) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            record = await service.schedule_hearing(
                interaction.guild_id, interaction.user.id, case_id, hearing_at=hearing_at,
                idempotency_key=str(interaction.id),
            )
            await send_private_lines(
                interaction, _case_summary(interaction.locale, record), view=links(interaction, record.id),
            )

    @cases.command(name="decide_challenge", description=command_description("court.case.decide_challenge"))
    @app_commands.describe(
        case_id=command_description("court.case.id"), outcome=command_description("court.case.outcome"),
        reason=command_description("court.case.public_reason"),
    )
    @app_commands.choices(outcome=[
        _choice(f"court.case.choice.outcome.{outcome.value.lower()}", outcome.value) for outcome in AdministrativeOutcome
    ])
    async def decide_challenge(
        interaction: discord.Interaction, case_id: app_commands.Range[int, 1], outcome: app_commands.Choice[str],
        reason: app_commands.Range[str, 1, ACT_DECISION_REASON_MAX_LENGTH],
    ) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            try:
                decision_outcome = AdministrativeOutcome(outcome.value)
            except ValueError:
                raise CourtCaseError(CourtCaseErrorReason.INVALID_OUTCOME) from None
            result = await service.decide_challenge(
                interaction.guild_id, interaction.user.id, case_id, outcome=decision_outcome, reason=reason,
                idempotency_key=str(interaction.id),
            )
            await send_decision(interaction, result)

    @cases.command(name="decide_merits", description=command_description("court.case.decide_merits"))
    @app_commands.describe(
        case_id=command_description("court.case.id"),
        outcome=command_description("court.case.outcome"),
        reason=command_description("court.case.public_reason"),
        article=command_description("court.case.sentence.article"),
        fine=command_description("court.case.sentence.fine"),
        fine_min=command_description("court.case.sentence.fine_min"),
        fine_max=command_description("court.case.sentence.fine_max"),
        custody_hours=command_description("court.case.sentence.custody_hours"),
        custody_min=command_description("court.case.sentence.custody_min"),
        custody_max=command_description("court.case.sentence.custody_max"),
    )
    @app_commands.choices(outcome=[
        _choice(f"court.case.merits.{item.value.lower()}", item.value) for item in MeritsOutcome
    ])
    async def decide_merits(
        interaction: discord.Interaction, case_id: app_commands.Range[int, 1], outcome: app_commands.Choice[str],
        reason: app_commands.Range[str, 1, ACT_DECISION_REASON_MAX_LENGTH],
        article: app_commands.Range[str, 1, ARTICLE_MAX_LENGTH] | None = None,
        fine: app_commands.Range[int, FINE_RANGE[0], FINE_RANGE[1]] | None = None,
        fine_min: app_commands.Range[int, 0] | None = None,
        fine_max: app_commands.Range[int, 0] | None = None,
        custody_hours: app_commands.Range[int, CUSTODY_RANGE[0], CUSTODY_RANGE[1]] | None = None,
        custody_min: app_commands.Range[int, 0] | None = None,
        custody_max: app_commands.Range[int, 0] | None = None,
    ) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            try:
                selected = MeritsOutcome(outcome.value)
            except ValueError:
                raise CourtCaseError(CourtCaseErrorReason.INVALID_OUTCOME) from None
            sentence = None
            fine_term = _sanction_term(fine, fine_min, fine_max)
            custody_term = _sanction_term(custody_hours, custody_min, custody_max)
            if article is not None or fine_term is not None or custody_term is not None:
                if article is None:
                    raise CourtCaseError(CourtCaseErrorReason.INVALID_SENTENCE)
                try:
                    sentence = CourtSentence(article, fine=fine_term, custody=custody_term)
                except ValueError:
                    raise CourtCaseError(CourtCaseErrorReason.INVALID_SENTENCE) from None
            result = await service.decide_merits(
                interaction.guild_id, interaction.user.id, case_id, outcome=selected, reason=reason,
                idempotency_key=str(interaction.id), sentence=sentence,
            )
            await send_decision(interaction, result)

    @cases.command(name="decision", description=command_description("court.case.decision"))
    @app_commands.describe(case_id=command_description("court.case.id"))
    @screen
    async def decision(interaction: discord.Interaction, case_id: app_commands.Range[int, 1]) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            result = await service.decision(interaction.guild_id, case_id)
            if result is None:
                await send_private_lines(interaction, message(interaction.locale, "court.case.decision.pending"))
                return
            await send_decision(interaction, result)

    @cases.command(name="fine_status", description=command_description("court.case.fine_status"))
    @app_commands.describe(case_id=command_description("court.case.id"))
    @screen
    async def fine_status(interaction: discord.Interaction, case_id: app_commands.Range[int, 1]) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            status = await service.fine_status(interaction.guild_id, interaction.user.id, case_id)
            key = status.value if status is not None else "not_found"
            await send_private_lines(interaction, message(interaction.locale, f"court.case.fine_status.{key}"))

    @cases.command(name="returns", description=command_description("court.case.returns"))
    @app_commands.describe(
        act_kind=command_description("court.case.return_kind"), page=command_description("court.case.page"),
    )
    @app_commands.choices(act_kind=[
        _choice(f"court.case.choice.act_kind.{kind.value.lower()}", kind.value) for kind in ActKind
    ])
    @screen
    async def list_returns(
        interaction: discord.Interaction, act_kind: app_commands.Choice[str], page: app_commands.Range[int, 1, CASE_MAX_PAGE] = 1,
    ) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            try:
                kind = ActKind(act_kind.value)
            except ValueError:
                raise CourtCaseError(CourtCaseErrorReason.INVALID_REQUEST) from None
            records = await service.list_returns(interaction.guild_id, kind, page=page)
            locale = interaction.locale
            view = Actions(interaction)
            view.select("ui.choose_case", ((r.case_id, f"#{r.case_id} · " + _revision_number(
                locale, r.act_kind, r.revision_id,
            )) for r in records), decision.callback)
            view.pages(partial(list_returns.callback, act_kind=act_kind), page,
                       len(records) == CASE_PAGE_SIZE and page < CASE_MAX_PAGE)
            if not records:
                await send_private_lines(interaction, message(locale, "court.case.returns.empty", page=str(page)), view=view)
                return
            parts = [message(locale, f"court.case.returns.{kind.value.lower()}", page=str(page))]
            parts.extend(_decision_row(locale, record) for record in records)
            if len(records) == CASE_PAGE_SIZE and page < CASE_MAX_PAGE:
                parts.append(message(locale, "court.case.list.next", page=str(page + 1)))
            await send_private_lines(interaction, *parts, view=view)

    court.add_command(cases)


def add_court_commands(
    tree: app_commands.CommandTree, *, guild_scope: discord.Object, service: CourtService,
    case_service: CourtCaseService | None = None, currency_symbol: str = "₵",
) -> None:
    court = app_commands.Group(name="court", description=command_description("court"))

    @court.command(name="nominate", description=command_description("court.nominate"))
    @app_commands.describe(candidate=command_description("court.candidate"), reason=command_description("court.reason"))
    async def nominate(
        interaction: discord.Interaction, candidate: discord.Member, reason: app_commands.Range[str, 1, COURT_REASON_MAX_LENGTH],
    ) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            if candidate.bot or candidate.guild.id != guild_scope.id:
                await send_private_lines(interaction, message(interaction.locale, "court.error.invalid_candidate"))
                return
            nomination = await service.nominate(
                interaction.guild_id, interaction.user.id, candidate_user_id=candidate.id, reason=reason,
                idempotency_key=str(interaction.id),
            )
            await send_private_lines(interaction, *_nomination_details(interaction.locale, nomination))

    @court.command(name="approve", description=command_description("court.approve"))
    @app_commands.describe(nomination_id=command_description("court.nomination_id"), reason=command_description("court.reason"))
    async def approve(
        interaction: discord.Interaction, nomination_id: app_commands.Range[int, 1],
        reason: app_commands.Range[str, 1, COURT_REASON_MAX_LENGTH],
    ) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            nomination = await service.approve(interaction.guild_id, interaction.user.id, nomination_id, reason=reason)
            await send_private_lines(interaction, *_nomination_details(interaction.locale, nomination))

    @court.command(name="propose_removal", description=command_description("court.propose_removal"))
    @app_commands.describe(reason=command_description("court.reason"))
    async def propose_removal(
        interaction: discord.Interaction, reason: app_commands.Range[str, 1, COURT_REASON_MAX_LENGTH],
    ) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            proposal = await service.propose_removal(
                interaction.guild_id, interaction.user.id, reason=reason, idempotency_key=str(interaction.id),
            )
            await send_private_lines(interaction, message(
                interaction.locale, "court.removal.proposal", proposal_id=str(proposal.id),
                nomination_id=str(proposal.nomination_id),
            ))

    @court.command(name="approve_removal", description=command_description("court.approve_removal"))
    @app_commands.describe(proposal_id=command_description("court.removal.proposal_id"))
    async def approve_removal(interaction: discord.Interaction, proposal_id: app_commands.Range[int, 1]) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            proposal = await service.approve_removal(interaction.guild_id, interaction.user.id, proposal_id)
            locale = interaction.locale
            if proposal.second_signed_at is None:
                await send_private_lines(interaction, message(locale, "court.case.substitute.one_signature"))
                return
            await send_private_lines(interaction, message(
                locale, "court.removal.confirmed", at=discord.utils.format_dt(proposal.second_signed_at, style="f"),
            ))

    @court.command(name="removal", description=command_description("court.removal"))
    @app_commands.describe(proposal_id=command_description("court.removal.proposal_id"))
    @screen
    async def removal_details(interaction: discord.Interaction, proposal_id: app_commands.Range[int, 1]) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            proposal = await service.removal_details(interaction.guild_id, interaction.user.id, proposal_id)
            locale = interaction.locale
            count = sum(signer is not None for signer in (proposal.first_senator_id, proposal.second_senator_id))
            await send_private_lines(
                interaction,
                message(
                    locale, "court.removal.details", proposal_id=str(proposal.id), nomination_id=str(proposal.nomination_id),
                ),
                message(locale, "court.approvals", count=str(count)),
                message(locale, "court.removal.reason"),
                *_escaped_text_parts(proposal.reason),
            )

    @court.command(name="current", description=command_description("court.current"))
    @screen
    async def current(interaction: discord.Interaction) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            nomination = await service.current(interaction.guild_id)
            if nomination is None:
                await send_private_lines(interaction, message(interaction.locale, "court.vacant"))
                return
            await send_private_lines(
                interaction, message(interaction.locale, "court.current"),
                *_nomination_details(interaction.locale, nomination),
            )

    @court.command(name="nomination", description=command_description("court.nomination"))
    @app_commands.describe(nomination_id=command_description("court.nomination_id"))
    @screen
    async def nomination_details(interaction: discord.Interaction, nomination_id: app_commands.Range[int, 1]) -> None:
        async with _court_response(interaction):
            _require_guild(interaction, guild_scope)
            nomination = await service.get_nomination(interaction.guild_id, nomination_id)
            view = Actions(interaction)
            if nomination.approval_count < 2 and nomination.removed_at is None:
                view.form("menu.sign", approve.callback, nomination.id, Field("ui.reason", COURT_REASON_MAX_LENGTH))
            await send_private_lines(interaction, *_nomination_details(interaction.locale, nomination), view=view)

    if case_service is not None:
        _add_case_commands(tree, court, guild_scope, case_service, currency_symbol)
    tree.add_command(court, guild=guild_scope)
