"""Guild-scoped Discord commands for one-off company jobs."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from functools import partial

import discord
from discord import app_commands

from civitas.app.citizens import CitizenshipAccessError
from civitas.app.private_jobs import PrivateJobError, PrivateJobService
from civitas.domain.ledger import LedgerError, LedgerErrorReason
from civitas.domain.private_jobs import PrivateJob

from .history import screen
from .confirmation import OperationConfirmation
from .controls import Actions, Field
from .panel import defer_reply
from .graphics import cards_enabled
from .job_art import Listing, board, job_card
from .localization import command_description, message
from .responses import send_private_lines

_WORK_ERRORS = (CitizenshipAccessError, PrivateJobError, LedgerError)
_PAGE_SIZE = 10


def _error_reply(locale: discord.Locale, error: CitizenshipAccessError | PrivateJobError | LedgerError) -> str:
    if isinstance(error, CitizenshipAccessError):
        return message(locale, f"access.{error.reason.value}")
    if isinstance(error, PrivateJobError):
        return message(locale, f"work.error.{error.reason.value}")
    return message(locale, f"wallet.error.{error.reason.value}")


@asynccontextmanager
async def _work_response(interaction: discord.Interaction) -> AsyncIterator[None]:
    await defer_reply(interaction)
    try:
        yield
    except _WORK_ERRORS as error:
        await send_private_lines(interaction, _error_reply(interaction.locale, error))


def _title(title: str) -> str:
    return discord.utils.escape_markdown(" ".join(title.split()))


def _job_row(locale: discord.Locale, job: PrivateJob, currency_symbol: str) -> str:
    return message(
        locale,
        "work.row",
        id=str(job.id),
        title=_title(job.title),
        company=str(job.company_id),
        amount=f"{job.amount} {currency_symbol}",
        status=message(locale, f"work.status.{job.status.value.lower()}"),
    )


def _job_details(locale: discord.Locale, job: PrivateJob, currency_symbol: str) -> list[str]:
    rows = [
        _job_row(locale, job, currency_symbol),
        message(locale, "work.deadline", date=discord.utils.format_dt(job.deadline, style="f")),
        message(locale, "work.terms", text=discord.utils.escape_markdown(job.terms)),
    ]
    if job.worker_discord_user_id is not None:
        rows.append(message(locale, "work.worker", worker=f"<@{job.worker_discord_user_id}>"))
    for key, value in (
        ("work.evidence", job.evidence), ("work.dispute_reason", job.dispute_reason),
        ("work.close_reason", job.close_reason),
    ):
        if value:
            rows.append(message(locale, key, text=discord.utils.escape_markdown(value)))
    return rows


async def _send_jobs(
    interaction: discord.Interaction, jobs: tuple[PrivateJob, ...], *, view: str, page: int, currency_symbol: str,
    controls: Actions, select_job: Callable[..., Awaitable[None]],
) -> None:
    locale = interaction.locale
    rows = tuple(Listing.company(job).at(interaction.created_at) for job in jobs)
    controls.select("ui.job", ((row.number, f"#{row.number} · {row.title}") for row in rows), select_job,
                    descriptions={row.number: row.description(locale, currency_symbol) for row in rows})
    draw = partial(board, locale, rows, currency_symbol,
                   "ui.work_mine" if view == "mine" else "ui.work", page)
    if not jobs:
        await send_private_lines(interaction, message(locale, f"work.{view}.empty"), view=controls, draw=draw)
        return
    lines = [message(locale, f"work.{view}.title"), *(_job_row(locale, job, currency_symbol) for job in jobs)]
    if cards_enabled(interaction):
        lines = [f"**{_title(job.title)}**   ·   #{job.id}\n"
                 f"**{job.amount} {currency_symbol}**   ·   {message(locale, 'work.status.' + job.status.value.lower())}"
                 f"   ·   {discord.utils.format_dt(job.deadline, 'R')}\n" for job in jobs]
    elif len(jobs) == _PAGE_SIZE:
        lines.append(message(locale, f"work.{view}.next", page=str(page + 1)))
    await send_private_lines(interaction, *lines, view=controls, title=message(locale, f'work.{view}.title'),
                             color=0x53BBA2, draw=draw, image_hint=message(locale, "jobs.list.details"))


def _decision_choice(value: str) -> app_commands.Choice[str]:
    key = f"work.decision.{value}"
    return app_commands.Choice(name=app_commands.locale_str(message(None, key), key=key), value=value)


def add_private_job_commands(
    tree: app_commands.CommandTree,
    *,
    guild_scope: discord.Object,
    private_jobs_service: PrivateJobService,
    currency_symbol: str = "₵",
) -> None:
    work = app_commands.Group(name="work", description=command_description("work"))
    tree.add_command(work, guild=guild_scope)

    @work.command(name="publish", description=command_description("work.publish"))
    @app_commands.describe(
        company_id=command_description("work.company"), title=command_description("work.title"),
        terms=command_description("work.terms"), amount=command_description("work.amount"),
        hours=command_description("work.hours"), reason=command_description("work.reason"),
    )
    async def publish(
        interaction: discord.Interaction,
        company_id: app_commands.Range[int, 1],
        title: app_commands.Range[str, 1, 80],
        terms: app_commands.Range[str, 1, 500],
        amount: app_commands.Range[int, 1],
        hours: app_commands.Range[int, 1],
        reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _work_response(interaction):
            try:
                deadline = interaction.created_at + timedelta(hours=hours)
            except OverflowError:
                await send_private_lines(interaction, message(interaction.locale, "work.error.invalid_deadline"))
                return
            prompt = message(
                interaction.locale, "work.publish.preview", title=_title(title), company=str(company_id),
                amount=f"{amount} {currency_symbol}", deadline=discord.utils.format_dt(deadline, style="f"),
            )

            async def commit(click: discord.Interaction, key: str) -> str:
                try:
                    job = await private_jobs_service.publish_job(
                        click.guild_id, click.user.id, company_id=company_id, title=title, terms=terms,
                        amount=amount, deadline=deadline, reason=reason, idempotency_key=key,
                    )
                except LedgerError as error:
                    if error.reason is LedgerErrorReason.INSUFFICIENT_FUNDS:
                        return message(click.locale, "work.error.insufficient_company_funds")
                    return _error_reply(click.locale, error)
                except (CitizenshipAccessError, PrivateJobError) as error:
                    return _error_reply(click.locale, error)
                return _job_row(click.locale, job, currency_symbol)

            confirmation = OperationConfirmation(
                guild_id=guild_scope.id, actor_id=interaction.user.id, locale=interaction.locale, commit=commit,
            )
            await confirmation.show(interaction, prompt)

    def browser(interaction, jobs, page, *, personal=False):
        view = Actions(interaction)
        view.pages(mine.callback if personal else list_jobs.callback, page, len(jobs) == _PAGE_SIZE)
        if personal:
            view.button("ui.work", list_jobs.callback)
        else:
            view.button("ui.work_mine", mine.callback)
        npc = tree.get_command("jobs", guild=guild_scope)
        if isinstance(npc, app_commands.Group) and (other := npc.get_command("list")):
            view.button("ui.jobs", other.callback)
        return view

    def actions(interaction, job: PrivateJob, viewer_id: int | None = None):
        view = Actions(interaction)
        allowed = private_jobs_service.available_actions(job, interaction.user.id, viewer_id)
        if "claim" in allowed:
            view.button("ui.claim", partial(claim.callback, job_id=job.id), style=discord.ButtonStyle.success)
        if "submit" in allowed:
            view.form("ui.submit", submit.callback, job.id, Field("ui.proof", 500, paragraph=True))
        if "cancel" in allowed:
            view.form("ui.cancel", cancel.callback, job.id, Field("ui.reason"), style=discord.ButtonStyle.danger)
        if "accept" in allowed:
            view.form("ui.pay", accept.callback, job.id, Field("ui.reason"), style=discord.ButtonStyle.success)
        if "dispute" in allowed:
            view.form("ui.dispute", dispute.callback, job.id, Field("ui.reason"), style=discord.ButtonStyle.danger)
        if "resolve" in allowed:
            async def pay(click, job_id, reason):
                await resolve.callback(click, job_id, _decision_choice("pay"), reason)

            async def refund(click, job_id, reason):
                await resolve.callback(click, job_id, _decision_choice("refund"), reason)

            view.form("ui.pay", pay, job.id, Field("ui.reason"), style=discord.ButtonStyle.success)
            view.form("ui.refund", refund, job.id, Field("ui.reason"), style=discord.ButtonStyle.danger)
        view.button("ui.details", partial(list_jobs.callback, job_id=job.id))
        view.button("ui.work_mine", mine.callback)
        view.button("ui.work", list_jobs.callback)
        return view

    async def show_job(interaction, job, *, viewer=None, detail=False):
        locale = interaction.locale
        lines = (_job_details(locale, job, currency_symbol) if detail
                 else [_job_row(locale, job, currency_symbol)])
        await send_private_lines(
            interaction, *lines, view=actions(interaction, job, viewer), title=message(locale, "ui.work"),
            draw=partial(job_card, locale, Listing.company(job).at(interaction.created_at), currency_symbol),
        )

    @work.command(name="list", description=command_description("work.list"))
    @app_commands.describe(job_id=command_description("work.id"), page=command_description("work.page"))
    @screen
    async def list_jobs(
        interaction: discord.Interaction, job_id: app_commands.Range[int, 1] | None = None,
        page: app_commands.Range[int, 1] = 1,
    ) -> None:
        async with _work_response(interaction):
            if job_id is not None:
                job, viewer = await private_jobs_service.job_access(interaction.guild_id, interaction.user.id, job_id)
                await show_job(interaction, job, viewer=viewer, detail=True)
                return
            jobs = await private_jobs_service.list_jobs(interaction.guild_id, interaction.user.id, page=page)
            await _send_jobs(
                interaction, jobs, view="list", page=page, currency_symbol=currency_symbol,
                controls=browser(interaction, jobs, page), select_job=list_jobs.callback,
            )

    @work.command(name="mine", description=command_description("work.mine"))
    @app_commands.describe(page=command_description("work.page"))
    @screen
    async def mine(interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1) -> None:
        async with _work_response(interaction):
            jobs = await private_jobs_service.list_my_jobs(interaction.guild_id, interaction.user.id, page=page)
            await _send_jobs(
                interaction, jobs, view="mine", page=page, currency_symbol=currency_symbol,
                controls=browser(interaction, jobs, page, personal=True), select_job=list_jobs.callback,
            )

    @work.command(name="claim", description=command_description("work.claim"))
    @app_commands.describe(job_id=command_description("work.id"))
    async def claim(interaction: discord.Interaction, job_id: app_commands.Range[int, 1]) -> None:
        async with _work_response(interaction):
            job = await private_jobs_service.claim_job(interaction.guild_id, interaction.user.id, job_id)
            await show_job(interaction, job)

    @work.command(name="submit", description=command_description("work.submit"))
    @app_commands.describe(job_id=command_description("work.id"), evidence=command_description("work.evidence"))
    async def submit(
        interaction: discord.Interaction, job_id: app_commands.Range[int, 1], evidence: app_commands.Range[str, 1, 500],
    ) -> None:
        async with _work_response(interaction):
            job = await private_jobs_service.submit_job(interaction.guild_id, interaction.user.id, job_id, evidence=evidence)
            await show_job(interaction, job)

    async def apply_action(
        interaction: discord.Interaction, job_id: int, reason: str, operation: Callable[..., Awaitable[PrivateJob]],
    ) -> None:
        async with _work_response(interaction):
            job = await operation(interaction.guild_id, interaction.user.id, job_id, reason=reason)
            await show_job(interaction, job)

    @work.command(name="accept", description=command_description("work.accept"))
    @app_commands.describe(job_id=command_description("work.id"), reason=command_description("work.reason"))
    async def accept(
        interaction: discord.Interaction, job_id: app_commands.Range[int, 1], reason: app_commands.Range[str, 1, 200],
    ) -> None:
        await apply_action(interaction, job_id, reason, private_jobs_service.accept_job)

    @work.command(name="cancel", description=command_description("work.cancel"))
    @app_commands.describe(job_id=command_description("work.id"), reason=command_description("work.reason"))
    async def cancel(
        interaction: discord.Interaction, job_id: app_commands.Range[int, 1], reason: app_commands.Range[str, 1, 200],
    ) -> None:
        await apply_action(interaction, job_id, reason, private_jobs_service.cancel_job)

    @work.command(name="dispute", description=command_description("work.dispute"))
    @app_commands.describe(job_id=command_description("work.id"), reason=command_description("work.reason"))
    async def dispute(
        interaction: discord.Interaction, job_id: app_commands.Range[int, 1], reason: app_commands.Range[str, 1, 200],
    ) -> None:
        await apply_action(interaction, job_id, reason, private_jobs_service.dispute_job)

    @work.command(name="resolve", description=command_description("work.resolve"))
    @app_commands.describe(
        job_id=command_description("work.id"), decision=command_description("work.decision"),
        reason=command_description("work.reason"),
    )
    @app_commands.choices(decision=[_decision_choice("pay"), _decision_choice("refund")])
    async def resolve(
        interaction: discord.Interaction, job_id: app_commands.Range[int, 1], decision: app_commands.Choice[str],
        reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _work_response(interaction):
            job = await private_jobs_service.resolve_job(
                interaction.guild_id, interaction.user.id, job_id, pay=decision.value == "pay", reason=reason,
            )
            await show_job(interaction, job)
