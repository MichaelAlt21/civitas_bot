"""Discord views of manual election protocols and current public offices."""

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial

import discord
from discord import app_commands

from civitas.app.citizens import CitizenshipAccessError, is_discord_id
from civitas.app.government import GovernmentError, GovernmentErrorReason, GovernmentService
from civitas.domain.government import CrisisResolution, Election, ElectionCancellation, ElectionStatus, Impeachment, OfficeKind, OfficeTerm

from . import graphics
from .campaigns import campaign_views, guided_tally, platforms
from .portraits import Portrait, can_attach, portraits
from .controls import Action, Actions, Field, Form
from .localization import command_description, message
from .responses import proportion_bar, send_lines, send_private_lines, via_menu
from .roles import safe_assignable_role, set_member_role

logger = logging.getLogger(__name__)
_SYNC_INTERVAL_SECONDS = 60
_CANDIDATE_ID = re.compile(r"(?:([0-9]{1,20})|<@!?([0-9]{1,20})>)")
_VOTE_COUNT = re.compile(r"[0-9]{1,10}")
_VOTER_PAGE_SIZE = 20


def _candidate_id(text: str, reason: GovernmentErrorReason) -> int:
    match = _CANDIDATE_ID.fullmatch(text.strip())
    if match is None:
        raise GovernmentError(reason)
    identifier = int(match.group(1) or match.group(2))
    if not is_discord_id(identifier):
        raise GovernmentError(reason)
    return identifier


def _candidates(text: str) -> tuple[int, ...]:
    reason = GovernmentErrorReason.INVALID_CANDIDATES
    candidates = tuple(_candidate_id(part, reason) for part in text.split(","))
    if len(set(candidates)) != len(candidates):
        raise GovernmentError(reason)
    return candidates


def _tallies(text: str) -> dict[int, int]:
    tallies = {}
    reason = GovernmentErrorReason.INVALID_TALLY
    for entry in text.split(","):
        candidate, _, votes = entry.partition("=")
        identifier = _candidate_id(candidate, reason)
        votes = votes.strip()
        if identifier in tallies or _VOTE_COUNT.fullmatch(votes) is None:
            raise GovernmentError(reason)
        tallies[identifier] = int(votes)
    return tallies


def _office_choices() -> list[app_commands.Choice[str]]:
    choices = []
    for office in OfficeKind:
        key = f"government.office.{office.value.lower()}"
        name = app_commands.locale_str(message(None, key), key=key)
        choices.append(app_commands.Choice(name=name, value=office.value))
    return choices


def _office_row(locale: discord.Locale, term: OfficeTerm) -> str:
    if term.office == OfficeKind.PARLIAMENT:
        office = message(locale, "government.office.parliament_seat", seat=str(term.seat))
    else:
        office = message(locale, "government.office.president")
    return message(
        locale, "government.offices.row", office=office, holder=f"<@{term.holder_discord_user_id}>",
        start=discord.utils.format_dt(term.starts_at, style="f"),
        end=discord.utils.format_dt(term.ends_at, style="f"),
    )


def _election_outcome(election: Election) -> str | None:
    if not election.failed:
        return None
    if election.opens_political_crisis:
        return "crisis" if election.is_political_crisis_open else "crisis_resolved"
    return "retry"


def _election_row(locale: discord.Locale, election: Election, *, summarize_outcome: bool = False) -> str:
    status = "cancelled" if election.is_cancelled else election.status.value.lower()
    row = message(
        locale, "election.results.row", id=str(election.id),
        office=message(locale, f"government.office.{election.office.value.lower()}"),
        status=message(locale, f"election.status.{status}"),
    )
    outcome = _election_outcome(election) if summarize_outcome and not election.is_cancelled else None
    return f"{row} · {message(locale, f'election.outcome.{outcome}.short')}" if outcome else row


def _election_details(locale: discord.Locale, election: Election) -> list[str]:
    rows = [
        _election_row(locale, election),
        message(
            locale, "election.detail.window", start=discord.utils.format_dt(election.opens_at, style="f"),
            end=discord.utils.format_dt(election.extended_until or election.closes_at, style="f"),
        ),
        message(
            locale, "election.detail.eligible", count=str(len(election.eligible_citizen_ids)),
            quorum=str(election.quorum),
        ),
    ]
    if election.ballot_url:
        rows.append(f"<{election.ballot_url}>")
    if election.retry_of_id is not None:
        rows.append(message(locale, "election.detail.retry", id=str(election.retry_of_id)))
    if election.replacement_of_id is not None:
        rows.append(message(locale, "election.detail.replacement", id=str(election.replacement_of_id)))

    cancellation = election.cancellation
    if cancellation is not None and cancellation.confirmed_at is not None:
        rows.extend((
            message(locale, "election.cancel.confirmed_at", date=discord.utils.format_dt(cancellation.confirmed_at, style="f")),
            _cancellation_reason(locale, cancellation),
        ))
        return rows

    protocol = election.protocol
    if protocol is None:
        if election.candidate_discord_user_ids:
            rows.append(message(locale, "election.detail.candidates"))
            rows.extend(f"<@{user_id}>" for user_id in election.candidate_discord_user_ids)
    else:
        source = protocol.source_url.replace("<", "%3C").replace(">", "%3E")
        rows.extend((
            message(locale, "election.detail.source", url=source),
            message(locale, "election.detail.participants", count=str(protocol.participants)),
            message(locale, "election.detail.tally"),
        ))
        for tally in sorted(protocol.tallies, key=lambda item: -item.votes):
            share = proportion_bar(tally.votes, protocol.participants)
            rows.append(f"<@{tally.candidate_discord_user_id}> · {tally.votes} · {share}")
        abstentions = protocol.participants - sum(tally.votes for tally in protocol.tallies)
        rows.append(message(locale, "election.detail.abstained", count=str(abstentions)))
        winners = set(protocol.winners)
        if winners and election.certified_at is not None:
            rows.append(message(locale, "election.detail.winners"))
            rows.extend(
                f"<@{tally.candidate_discord_user_id}>" for tally in protocol.tallies
                if tally.candidate_citizen_id in winners
            )

    if election.certified_at is not None:
        rows.append(message(
            locale, "election.detail.certified", date=discord.utils.format_dt(election.certified_at, style="f")
        ))
    outcome = _election_outcome(election)
    if outcome is not None:
        rows.append(message(locale, f"election.outcome.{outcome}.detail"))
    return rows


def _crisis_resolution_reply(locale: discord.Locale, resolution: CrisisResolution) -> str:
    status = "confirmed" if resolution.confirmed_at is not None else "pending"
    return message(locale, f"election.crisis.resolution_{status}", id=str(resolution.election_id))


def _cancellation_reply(locale: discord.Locale, cancellation: ElectionCancellation) -> str:
    status = "confirmed" if cancellation.confirmed_at is not None else "pending"
    return message(locale, f"election.cancel.{status}", id=str(cancellation.election_id))


def _public_reason(reason: str) -> str:
    flattened = " ".join(reason.split()).replace("<", "‹").replace(">", "›")
    return discord.utils.escape_mentions(discord.utils.escape_markdown(flattened, ignore_links=False))


def _cancellation_reason(locale: discord.Locale, cancellation: ElectionCancellation) -> str:
    return message(locale, "election.cancel.public_reason", reason=_public_reason(cancellation.public_reason))


def _impeachment_details(locale: discord.Locale, record: Impeachment) -> list[str]:
    rows = [
        message(locale, "impeachment.title", id=str(record.id), president=f"<@{record.president_discord_user_id}>"),
        message(locale, "impeachment.opened", date=discord.utils.format_dt(record.opened_at, style="f")),
        message(locale, "impeachment.threshold", quorum=str(record.quorum)),
    ]
    if record.eligible_citizen_ids:
        rows.append(message(locale, "impeachment.eligible", count=str(len(record.eligible_citizen_ids))))
    if record.source_url is None:
        rows.append(message(locale, "impeachment.awaiting_record"))
        return rows

    source = record.source_url.replace("<", "%3C").replace(">", "%3E")
    rows.extend((
        message(locale, "election.detail.source", url=source),
        message(locale, "impeachment.totals", participants=str(record.participants), votes_for=str(record.votes_for)),
    ))
    if record.public_reason:
        rows.append(message(locale, "impeachment.public_reason", reason=_public_reason(record.public_reason)))
    if record.confirmed_at is not None:
        rows.append(message(locale, "impeachment.confirmed", date=discord.utils.format_dt(record.confirmed_at, style="f")))
    elif record.has_support:
        rows.append(message(locale, "impeachment.awaiting_confirmation"))
    else:
        rows.append(message(locale, "impeachment.insufficient_support"))
    return rows


async def _send_voter_page(
    interaction: discord.Interaction, snapshot: tuple[int, ...], *, page: int, record_id: int, title_key: str,
    navigate: Action,
) -> None:
    locale = interaction.locale
    offset = (page - 1) * _VOTER_PAGE_SIZE
    ids = snapshot[offset:offset + _VOTER_PAGE_SIZE]
    view = Actions(interaction)
    view.pages(navigate, page, offset + len(ids) < len(snapshot))
    if not ids:
        await send_private_lines(interaction, message(locale, "election.voters.empty", page=str(page)), view=view)
        return
    pages = (len(snapshot) + _VOTER_PAGE_SIZE - 1) // _VOTER_PAGE_SIZE
    await send_private_lines(
        interaction,
        message(locale, title_key, id=str(record_id), count=str(len(snapshot)), page=str(page), pages=str(pages)),
        "```\n" + "\n".join(str(user_id) for user_id in ids) + "\n```", view=view,
    )


@asynccontextmanager
async def _commission_response(interaction: discord.Interaction) -> AsyncIterator[None]:
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        yield
    except CitizenshipAccessError as error:
        await send_private_lines(interaction, message(interaction.locale, f"access.{error.reason.value}"))
    except GovernmentError as error:
        await send_private_lines(interaction, message(interaction.locale, f"election.error.{error.reason.value}"))


async def _in_guild(interaction: discord.Interaction, guild_scope: discord.Object) -> bool:
    if interaction.guild_id == guild_scope.id:
        return True
    await interaction.response.send_message(message(interaction.locale, "access.wrong_guild"), ephemeral=True)
    return False


def add_government_commands(
    tree: app_commands.CommandTree, *, guild_scope: discord.Object, government_service: GovernmentService,
    court_service=None, prosecutor_service=None, senate_seats=0,
) -> None:
    government = app_commands.Group(name="government", description=command_description("government"))
    election = app_commands.Group(name="election", description=command_description("election"))
    commission = app_commands.Group(name="commission", description=command_description("election.commission"))
    election.add_command(commission)
    tree.add_command(government, guild=guild_scope)
    tree.add_command(election, guild=guild_scope)

    async def result_chart(interaction, record):
        if not record.protocol or record.is_cancelled or not can_attach(interaction):
            return None
        visible = graphics.candidate_rows(record)
        people = await portraits(interaction, [uid for uid, _, _ in visible])
        for tally in record.protocol.tallies:
            fallback = f"{message(interaction.locale, 'card.citizen')} № {tally.candidate_citizen_id}"
            people.setdefault(tally.candidate_discord_user_id, Portrait(fallback))
        return partial(graphics.election, interaction.locale, record, people)

    @government.command(name="offices", description=command_description("government.offices"))
    async def offices(interaction: discord.Interaction) -> None:
        if not await _in_guild(interaction, guild_scope):
            return
        private = via_menu(interaction)
        await interaction.response.defer(thinking=True, **({"ephemeral": True} if private else {}))
        locale = interaction.locale
        terms = await government_service.list_offices(interaction.guild_id, interaction.user.id)
        rows = [_office_row(locale, term) for term in terms]
        vacant = message(locale, "art.vacant")
        seats = {term.seat: term.holder_discord_user_id
                 for term in terms if term.office == OfficeKind.PARLIAMENT}
        president = next((term.holder_discord_user_id for term in terms if term.office == OfficeKind.PRESIDENT), None)
        offices_by_id = [(message(locale, "government.office.president"), president)]
        if court_service and prosecutor_service:
            judge = await court_service.current(interaction.guild_id)
            prosecutor = await prosecutor_service.current(interaction.guild_id)
            for key, uid in (("menu.judge", judge.candidate_user_id if judge else None),
                             ("menu.prosecutor", prosecutor.subject_user_id if prosecutor else None)):
                label = message(locale, key)
                offices_by_id.append((label, uid))
                rows.append(f"{label} · " + (f"<@{uid}>" if uid else vacant))
        people = await portraits(interaction, [*seats.values(), *(uid for _, uid in offices_by_id)])

        def portrait(uid):
            return people.get(uid, Portrait(message(locale, "card.unknown"))) if uid else None

        officials = [(label, portrait(uid)) for label, uid in offices_by_id]
        senators = [(i, portrait(seats.get(i))) for i in sorted(set(range(1, senate_seats + 1)) | seats.keys())]
        panel = Actions(interaction, public=not private)
        panel.button("poll.ballots", ballots)
        panel.button("campaign.title", choose_board)
        panel.button("ui.results", results.callback)
        if not rows and not can_attach(interaction):
            await send_lines(interaction, message(locale, "government.offices.empty"), ephemeral=private, view=panel)
            return
        await send_lines(
            interaction, message(locale, "government.offices.title"), *rows, ephemeral=private,
            view=panel, draw=partial(graphics.government, locale, officials, senators),
        )

    def links(click):
        view = Actions(click)
        view.button("campaign.title", choose_board)
        view.button("menu.offices", offices.callback)
        view.button("ui.results", results.callback)
        return view

    async def ballots(click):
        async with _commission_response(click):
            polls = await government_service.ballots(click.guild_id, click.user.id)
            locale = click.locale
            if not polls:
                await send_private_lines(click, message(locale, "poll.empty"), view=links(click))
            for poll in polls:
                office = message(locale, f"government.office.{poll.office.value.lower()}")
                people = await portraits(click, poll.candidate_discord_user_ids) if can_attach(click) else {}
                view = links(click)
                if poll.url:
                    view.add_item(discord.ui.Button(label=message(locale, "campaign.vote"), url=poll.url, row=3))
                await send_private_lines(
                    click, f"**{office} · № {poll.id}**", message(locale, "poll.external"),
                    message(locale, "poll.info", seats=str(poll.seats), quorum=str(poll.quorum)),
                    message(locale, "poll.until", date=discord.utils.format_dt(poll.closes_at, "f")),
                    " · ".join(f"<@{uid}>" for uid in poll.candidate_discord_user_ids),
                    *platforms(poll.programs), view=view, draw=partial(graphics.ballot, locale, poll, people),
                )

    async def private_result(click, election_id):
        async with _commission_response(click):
            record = await government_service.get_public_result(click.guild_id, click.user.id, election_id)
            view = links(click)
            if government_service.is_commissioner(click.user.id):
                view.button("ui.inspect", partial(inspect_election.callback, election_id=record.id))
            await send_private_lines(click, *_election_details(click.locale, record), view=view,
                                     draw=await result_chart(click, record))

    def election_menu(interaction, records, *, public=False):
        broadcast = public and not via_menu(interaction)
        view = Actions(interaction, public=broadcast)
        view.button("campaign.title", choose_board)
        view.select("ui.election", ((r.id, _election_row(interaction.locale, r)) for r in records),
                    private_result if public else inspect_election.callback)
        if public:
            view.button("poll.ballots", ballots, style=discord.ButtonStyle.primary)
            view.button("menu.offices", offices.callback)
        return view

    @election.command(name="results", description=command_description("election.results"))
    @app_commands.describe(election_id=command_description("election.id"))
    async def results(
        interaction: discord.Interaction, election_id: app_commands.Range[int, 1] | None = None,
    ) -> None:
        if not await _in_guild(interaction, guild_scope):
            return
        private = via_menu(interaction)
        if private:
            await interaction.response.defer(thinking=True, ephemeral=True)
        else:
            await interaction.response.defer(thinking=True)
        locale = interaction.locale
        if election_id is not None:
            try:
                record = await government_service.get_public_result(interaction.guild_id, interaction.user.id, election_id)
            except GovernmentError as error:
                if error.reason not in (GovernmentErrorReason.ELECTION_NOT_FOUND, GovernmentErrorReason.RESULT_NOT_PUBLIC):
                    raise
                await send_lines(interaction, message(locale, "election.error.result_not_public"), ephemeral=private)
                return
            await send_lines(interaction, *_election_details(locale, record), ephemeral=private,
                             draw=await result_chart(interaction, record))
            return

        records = await government_service.list_results(interaction.guild_id, interaction.user.id)
        if not records:
            await send_lines(interaction, message(locale, "election.results.empty"), ephemeral=private,
                             view=election_menu(interaction, records, public=True))
            return
        await send_lines(
            interaction, message(locale, "election.results.title"),
            *(_election_row(locale, record, summarize_outcome=True) for record in records),
            message(locale, "election.results.inspect_hint"), ephemeral=private,
            view=election_menu(interaction, records, public=True),
        )

    async def choose_candidates(click, office, *, retry=None, replacement=None):
        selection = Actions(click)
        users = discord.ui.UserSelect(placeholder=message(click.locale, "ui.candidates"), max_values=25)
        office_name = message(click.locale, f"government.office.{office.value.lower()}")
        if retry or replacement:
            office_name += f" · #{retry or replacement}"

        async def selected(pick):
            identifiers = tuple(user.id for user in users.values)
            candidates = ", ".join(map(str, identifiers))

            async def start(submission, reason):
                await open_election.callback(
                    submission, office.value, candidates, reason, retry_of_id=retry, replacement_of_id=replacement,
                )

            async def reason(request):
                title = message(request.locale, "ui.open_vote", office=office_name)
                if retry or replacement:
                    key = "ui.retry_vote" if retry else "ui.replace_vote"
                    title = f"{message(request.locale, key)} #{retry or replacement}"
                await request.response.send_modal(Form(request, title, (Field("ui.reason"),), start))

            preview = Actions(pick)
            preview.button("ui.open", reason, style=discord.ButtonStyle.primary)
            names = " · ".join(f"<@{i}>" for i in identifiers)
            await pick.response.send_message(
                f"**{office_name}** · {message(pick.locale, 'ui.review_members')}\n{names}",
                view=preview, ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
            )

        users.callback = selected
        selection.add_item(users)
        await click.response.send_message(
            message(click.locale, "ui.nominees", office=office_name), view=selection, ephemeral=True,
        )

    async def poll_instructions(click, *, record):
        await click.response.defer(ephemeral=True, thinking=True)
        people = await portraits(click, record.candidate_discord_user_ids, photos=False)
        locale = click.locale
        end = record.extended_until or record.closes_at
        labels = [f"{i} · <@{uid}> · " + discord.utils.escape_markdown(people[uid].name)
                  if uid in people else f"{i} · <@{uid}>"
                  for i, uid in enumerate(record.candidate_discord_user_ids, 1)]
        panel = Actions(click)
        panel.button("ui.voters", partial(voters.callback, election_id=record.id))
        panel.button("ui.refresh", partial(inspect_election.callback, election_id=record.id))
        await send_private_lines(
            click, message(locale, "campaign.setup", id=record.id,
                           office=message(locale, "government.office." + record.office.value.lower()),
                           end=discord.utils.format_dt(end, "f")),
            *labels, message(locale, "campaign.abstain"), view=panel,
        )

    def commission_details(locale, record, *, review=()):
        lines = _election_details(locale, record)
        if record.certified_at or record.cancellation:
            return lines
        if record.status in (ElectionStatus.OPEN, ElectionStatus.EXTENDED):
            end = record.extended_until or record.closes_at
            key = "campaign.extend" if record.extended_until else "campaign.wait"
            if datetime.now(UTC) >= end:
                key = "campaign.closed"
            lines.insert(1, message(locale, key, end=discord.utils.format_dt(end, "f")))
        elif record.protocol and "certify" not in review:
            lines.insert(1, message(locale, "campaign.signature"))
        return lines

    def protocol_actions(interaction, record: Election, *, people=None, review=()):
        view = Actions(interaction)
        view.button("ui.voters", partial(voters.callback, election_id=record.id))
        view.button("ui.refresh", partial(inspect_election.callback, election_id=record.id))
        if interaction.user.id in record.candidate_discord_user_ids and not record.certified_at and not record.is_cancelled:
            view.button("ui.active", active_elections.callback)
            return view
        if record.is_political_crisis_open:
            if record.crisis_resolution is None:
                view.form("ui.crisis", resolve_crisis.callback, record.id, Field("ui.reason"))
            elif "crisis" in review:
                view.form("ui.end_crisis", confirm_crisis.callback, record.id, Field("ui.reason"))
        elif record.is_cancelled:
            view.button("ui.replace_vote", partial(choose_candidates, office=record.office, replacement=record.id))
        elif record.failed and record.retry_of_id is None:
            view.button("ui.retry_vote", partial(choose_candidates, office=record.office, retry=record.id))
        elif record.certified_at is None:
            if record.status in (ElectionStatus.OPEN, ElectionStatus.EXTENDED):
                now = datetime.now(UTC)
                if now < (record.extended_until or record.closes_at):
                    if record.status == ElectionStatus.OPEN and not record.cancellation:
                        view.button("campaign.prepare", partial(poll_instructions, record=record), row=3)
                        if not record.ballot_url and record.opens_at <= now:
                            view.button("campaign.link", partial(publish, record=record), row=3,
                                        style=discord.ButtonStyle.primary)
                else:
                    view.button("campaign.tally", partial(guided_tally, record=record,
                                                          submit=record_protocol.callback, people=people),
                                style=discord.ButtonStyle.primary, row=3)
                    template = ", ".join(f"{i}=" for i in record.candidate_discord_user_ids)
                    source = record.ballot_url or (record.protocol.source_url if record.protocol else None)
                    view.form(
                        "ui.protocol", record_protocol.callback, record.id,
                        Field("ui.source", 500, default=source), Field("ui.participants", 10, number=True),
                        Field("ui.tallies", 4000, paragraph=True, default=template if len(template) <= 4000 else None),
                        Field("ui.reason"), style=discord.ButtonStyle.secondary,
                    )
            elif record.protocol is not None and "certify" in review:
                view.form("ui.certify", certify_election.callback, record.id, Field("ui.reason"),
                          style=discord.ButtonStyle.success)
            if record.cancellation is None:
                view.form("ui.cancel_vote", cancel_election.callback, record.id, Field("ui.public_reason"),
                          style=discord.ButtonStyle.danger)
            elif "cancel" in review:
                view.form("ui.confirm_cancel", confirm_cancellation.callback, record.id, Field("ui.reason"),
                          style=discord.ButtonStyle.danger)
        view.button("ui.active", active_elections.callback)
        return view

    choose_board, publish = campaign_views(
        government_service, _commission_response, ballots, commission_details, protocol_actions,
    )

    @commission.command(name="active", description=command_description("election.commission.active"))
    async def active_elections(interaction: discord.Interaction) -> None:
        async with _commission_response(interaction):
            locale = interaction.locale
            records = await government_service.list_unfinished_elections(interaction.guild_id, interaction.user.id)
            view = election_menu(interaction, records)
            for office in OfficeKind:
                view.button(f"ui.open_{office.value.lower()}", partial(choose_candidates, office=office))
            if not records:
                await send_private_lines(interaction, message(locale, "election.active.empty"), view=view)
                return
            await send_private_lines(
                interaction, message(locale, "election.active.title"),
                *(message(
                    locale, "election.active.row", election=_election_row(locale, record),
                    end=discord.utils.format_dt(record.extended_until or record.closes_at, style="f"),
                ) for record in records), message(locale, "election.active.inspect_hint"), view=view,
            )

    @commission.command(name="voters", description=command_description("election.commission.voters"))
    @app_commands.describe(
        election_id=command_description("election.id"), page=command_description("election.voters.page"),
    )
    async def voters(
        interaction: discord.Interaction, election_id: app_commands.Range[int, 1], page: app_commands.Range[int, 1] = 1,
    ) -> None:
        async with _commission_response(interaction):
            snapshot = await government_service.list_voter_snapshot(interaction.guild_id, interaction.user.id, election_id)
            await _send_voter_page(
                interaction, snapshot, page=page, record_id=election_id, title_key="election.voters.title",
                navigate=partial(voters.callback, election_id=election_id),
            )

    @commission.command(name="open", description=command_description("election.commission.open"))
    @app_commands.choices(office=_office_choices())
    @app_commands.describe(
        office=command_description("election.office"), candidates=command_description("election.candidates"),
        reason=command_description("election.reason"), retry_of_id=command_description("election.retry_of_id"),
        replacement_of_id=command_description("election.replacement_of_id"),
    )
    async def open_election(
        interaction: discord.Interaction,
        office: str,
        candidates: app_commands.Range[str, 1, 4000],
        reason: app_commands.Range[str, 1, 200],
        retry_of_id: app_commands.Range[int, 1] | None = None,
        replacement_of_id: app_commands.Range[int, 1] | None = None,
    ) -> None:
        async with _commission_response(interaction):
            record = await government_service.open_election(
                interaction.guild_id, interaction.user.id, office=OfficeKind(office),
                candidate_user_ids=_candidates(candidates), reason=reason,
                idempotency_key=str(interaction.id), retry_of_id=retry_of_id,
                replacement_of_id=replacement_of_id,
            )
            await send_private_lines(
                interaction, *commission_details(interaction.locale, record), view=protocol_actions(interaction, record),
            )

    @commission.command(name="record", description=command_description("election.commission.record"))
    @app_commands.describe(
        election_id=command_description("election.id"), source_url=command_description("election.source_url"),
        participants=command_description("election.participants"), tally=command_description("election.tally"),
        reason=command_description("election.reason"),
    )
    async def record_protocol(
        interaction: discord.Interaction,
        election_id: app_commands.Range[int, 1],
        source_url: app_commands.Range[str, 1, 500],
        participants: app_commands.Range[int, 0],
        tally: app_commands.Range[str, 1, 4000],
        reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _commission_response(interaction):
            record = await government_service.record_protocol(
                interaction.guild_id, interaction.user.id, election_id, source_url=source_url,
                participants=participants, tallies=_tallies(tally), reason=reason,
            )
            await send_private_lines(
                interaction, *commission_details(interaction.locale, record), view=protocol_actions(interaction, record),
            )

    @commission.command(name="inspect", description=command_description("election.commission.inspect"))
    @app_commands.describe(election_id=command_description("election.id"))
    async def inspect_election(interaction: discord.Interaction, election_id: app_commands.Range[int, 1]) -> None:
        async with _commission_response(interaction):
            record = await government_service.get_election(interaction.guild_id, interaction.user.id, election_id)
            locale = interaction.locale
            review = ()
            if record.protocol or record.cancellation or record.crisis_resolution:
                review = await government_service.independent_review(interaction.guild_id, interaction.user.id, record)
            rows = commission_details(locale, record, review=review)
            resolution = record.crisis_resolution
            if resolution is not None and resolution.confirmed_at is None:
                rows.append(_crisis_resolution_reply(locale, resolution))
                proposal = discord.utils.escape_mentions(discord.utils.escape_markdown(resolution.proposal_reason))
                rows.append(message(locale, "election.crisis.proposal_reason", reason=proposal))
            cancellation = record.cancellation
            if cancellation is not None and cancellation.confirmed_at is None:
                rows.extend((_cancellation_reply(locale, cancellation), _cancellation_reason(locale, cancellation)))
            people = None
            if record.status in (ElectionStatus.OPEN, ElectionStatus.EXTENDED):
                people = await portraits(interaction, record.candidate_discord_user_ids, photos=False)
            await send_private_lines(interaction, *rows,
                                     view=protocol_actions(interaction, record, people=people, review=review))

    @commission.command(name="certify", description=command_description("election.commission.certify"))
    @app_commands.describe(election_id=command_description("election.id"), reason=command_description("election.reason"))
    async def certify_election(
        interaction: discord.Interaction, election_id: app_commands.Range[int, 1],
        reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _commission_response(interaction):
            record = await government_service.certify_election(
                interaction.guild_id, interaction.user.id, election_id, reason=reason,
            )
            await send_private_lines(
                interaction, *_election_details(interaction.locale, record), view=protocol_actions(interaction, record),
            )

    @commission.command(name="resolve_crisis", description=command_description("election.commission.resolve_crisis"))
    @app_commands.describe(election_id=command_description("election.id"), reason=command_description("election.reason"))
    async def resolve_crisis(
        interaction: discord.Interaction, election_id: app_commands.Range[int, 1],
        reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _commission_response(interaction):
            resolution = await government_service.propose_crisis_resolution(
                interaction.guild_id, interaction.user.id, election_id, reason=reason,
            )
            await send_private_lines(interaction, _crisis_resolution_reply(interaction.locale, resolution))

    @commission.command(name="confirm_crisis", description=command_description("election.commission.confirm_crisis"))
    @app_commands.describe(election_id=command_description("election.id"), reason=command_description("election.reason"))
    async def confirm_crisis(
        interaction: discord.Interaction, election_id: app_commands.Range[int, 1],
        reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _commission_response(interaction):
            resolution = await government_service.confirm_crisis_resolution(
                interaction.guild_id, interaction.user.id, election_id, reason=reason,
            )
            await send_private_lines(interaction, _crisis_resolution_reply(interaction.locale, resolution))

    @commission.command(name="cancel", description=command_description("election.commission.cancel"))
    @app_commands.describe(
        election_id=command_description("election.id"), reason=command_description("election.cancel.public_reason"),
    )
    async def cancel_election(
        interaction: discord.Interaction, election_id: app_commands.Range[int, 1],
        reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _commission_response(interaction):
            cancellation = await government_service.propose_election_cancellation(
                interaction.guild_id, interaction.user.id, election_id, reason=reason,
            )
            await send_private_lines(interaction, _cancellation_reply(interaction.locale, cancellation))

    @commission.command(name="confirm_cancel", description=command_description("election.commission.confirm_cancel"))
    @app_commands.describe(election_id=command_description("election.id"), reason=command_description("election.reason"))
    async def confirm_cancellation(
        interaction: discord.Interaction, election_id: app_commands.Range[int, 1],
        reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _commission_response(interaction):
            cancellation = await government_service.confirm_election_cancellation(
                interaction.guild_id, interaction.user.id, election_id, reason=reason,
            )
            await send_private_lines(interaction, _cancellation_reply(interaction.locale, cancellation))

    _add_impeachment_commands(government, commission, guild_scope, government_service)


def _add_impeachment_commands(
    government: app_commands.Group, commission: app_commands.Group, guild_scope: discord.Object,
    service: GovernmentService,
) -> None:
    @government.command(name="impeachment", description=command_description("government.impeachment"))
    @app_commands.describe(impeachment_id=command_description("impeachment.id"))
    async def public_impeachment(
        interaction: discord.Interaction, impeachment_id: app_commands.Range[int, 1],
    ) -> None:
        if not await _in_guild(interaction, guild_scope):
            return
        private = via_menu(interaction)
        await interaction.response.defer(thinking=True, **({"ephemeral": True} if private else {}))
        locale = interaction.locale
        try:
            record = await service.get_public_impeachment(interaction.guild_id, interaction.user.id, impeachment_id)
        except GovernmentError as error:
            if error.reason != GovernmentErrorReason.IMPEACHMENT_NOT_FOUND:
                raise
            await send_lines(interaction, message(locale, "election.error.impeachment_not_found"), ephemeral=private)
            return
        await send_lines(interaction, *_impeachment_details(locale, record), ephemeral=private)

    @commission.command(name="open_impeachment", description=command_description("election.commission.open_impeachment"))
    async def open_impeachment(interaction: discord.Interaction) -> None:
        async with _commission_response(interaction):
            record = await service.open_impeachment(
                interaction.guild_id, interaction.user.id, idempotency_key=str(interaction.id),
            )
            locale = interaction.locale
            view = Actions(interaction)
            view.button("ui.voters", partial(impeachment_voters.callback, impeachment_id=record.id))
            view.form("ui.protocol", record_impeachment.callback, record.id, Field("ui.source", 500),
                      Field("ui.participants", 10, number=True), Field("ui.votes_for", 10, number=True),
                      Field("ui.public_reason"))
            await send_private_lines(
                interaction, *_impeachment_details(locale, record),
                message(locale, "impeachment.public_record_hint", id=str(record.id)), view=view,
            )

    @commission.command(
        name="impeachment_voters", description=command_description("election.commission.impeachment_voters"),
    )
    @app_commands.describe(
        impeachment_id=command_description("impeachment.id"), page=command_description("election.voters.page"),
    )
    async def impeachment_voters(
        interaction: discord.Interaction, impeachment_id: app_commands.Range[int, 1],
        page: app_commands.Range[int, 1] = 1,
    ) -> None:
        async with _commission_response(interaction):
            snapshot = await service.list_impeachment_voters(interaction.guild_id, interaction.user.id, impeachment_id)
            await _send_voter_page(
                interaction, snapshot, page=page, record_id=impeachment_id, title_key="impeachment.voters.title",
                navigate=partial(impeachment_voters.callback, impeachment_id=impeachment_id),
            )

    @commission.command(
        name="record_impeachment", description=command_description("election.commission.record_impeachment"),
    )
    @app_commands.describe(
        impeachment_id=command_description("impeachment.id"), source_url=command_description("impeachment.source_url"),
        participants=command_description("election.participants"), votes_for=command_description("impeachment.votes_for"),
        reason=command_description("impeachment.public_reason"),
    )
    async def record_impeachment(
        interaction: discord.Interaction, impeachment_id: app_commands.Range[int, 1],
        source_url: app_commands.Range[str, 1, 500], participants: app_commands.Range[int, 0],
        votes_for: app_commands.Range[int, 0], reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _commission_response(interaction):
            record = await service.record_impeachment(
                interaction.guild_id, interaction.user.id, impeachment_id,
                source_url=source_url, participants=participants, votes_for=votes_for, reason=reason,
            )
            await send_private_lines(interaction, *_impeachment_details(interaction.locale, record))

    @commission.command(
        name="confirm_impeachment", description=command_description("election.commission.confirm_impeachment"),
    )
    @app_commands.describe(
        impeachment_id=command_description("impeachment.id"), reason=command_description("election.reason"),
    )
    async def confirm_impeachment(
        interaction: discord.Interaction, impeachment_id: app_commands.Range[int, 1],
        reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _commission_response(interaction):
            record = await service.confirm_impeachment(
                interaction.guild_id, interaction.user.id, impeachment_id, reason=reason,
            )
            await send_private_lines(interaction, *_impeachment_details(interaction.locale, record))


async def _reconcile_office_roles(
    client: discord.Client, service: GovernmentService, guild_id: int, role_ids: dict[OfficeKind, int],
) -> None:
    guild = client.get_guild(guild_id)
    if guild is None or guild.unavailable:
        logger.warning("Сервер Discord недоступен для синхронизации должностей")
        return

    roles = {}
    for office, role_id in role_ids.items():
        role = safe_assignable_role(guild, role_id)
        if role is None:
            logger.warning("Проверьте ID, иерархию и права роли %s на сервере и в каналах", office.value)
            continue
        roles[office] = role
    if not roles:
        return

    for assignment in await service.office_role_assignments():
        role = roles.get(assignment.office)
        if role is None:
            continue
        try:
            await set_member_role(
                guild, role, assignment.discord_user_id, present=assignment.present,
                reason="Civitas public office sync",
            )
        except discord.HTTPException as error:
            logger.warning("Не удалось синхронизировать роль должности (HTTP %s)", error.status)


@asynccontextmanager
async def run_office_role_sync(
    client: discord.Client, service: GovernmentService | None, *, guild_id: int,
    president_role_id: int | None = None,
    parliament_role_id: int | None = None,
    get_role_ids: Callable[[], Awaitable[tuple[int | None, int | None]]] | None = None,
) -> AsyncIterator[None]:
    if service is None or (president_role_id is None and parliament_role_id is None and get_role_ids is None):
        yield
        return

    async def sync_periodically() -> None:
        await client.wait_until_ready()
        while not client.is_closed():
            try:
                current_president, current_parliament = (
                    await get_role_ids() if get_role_ids is not None else (president_role_id, parliament_role_id)
                )
                role_ids = {
                    office: role_id for office, role_id in (
                        (OfficeKind.PRESIDENT, current_president), (OfficeKind.PARLIAMENT, current_parliament),
                    ) if role_id is not None
                }
                if role_ids:
                    await _reconcile_office_roles(client, service, guild_id, role_ids)
            except Exception as error:
                logger.warning("Сверка ролей должностей завершилась ошибкой (%s)", type(error).__name__)
            await asyncio.sleep(_SYNC_INTERVAL_SECONDS)

    task = asyncio.create_task(sync_periodically())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
