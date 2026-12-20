"""Discord commands for public court appeals and commission certification."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

import discord
from discord import app_commands

from civitas.app.citizens import AccessDeniedReason, CitizenshipAccessError
from civitas.app.court_appeals import CourtAppeal, CourtAppealError, CourtAppealService

from .history import screen
from .controls import Action, Actions, Field, confirm_action
from .panel import defer_reply
from .localization import command_description, message
from .responses import send_private_lines

_VOTER_PAGE_SIZE = 20
_FINE_INTERVAL_SECONDS = 30
logger = logging.getLogger(__name__)


@asynccontextmanager
async def run_court_fines(client: discord.Client, service: CourtAppealService | None) -> AsyncIterator[None]:
    if service is None:
        yield
        return

    async def run() -> None:
        await client.wait_until_ready()
        while not client.is_closed():
            try:
                await service.reconcile_fines()
            except Exception as error:
                logger.warning("Ошибка обработки судебных штрафов (%s)", type(error).__name__)
            await asyncio.sleep(_FINE_INTERVAL_SECONDS)

    task = asyncio.create_task(run())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@asynccontextmanager
async def _appeal_response(interaction: discord.Interaction) -> AsyncIterator[None]:
    await defer_reply(interaction)
    try:
        yield
    except CitizenshipAccessError as error:
        await send_private_lines(interaction, message(interaction.locale, f"access.{error.reason.value}"))
    except CourtAppealError as error:
        await send_private_lines(interaction, message(interaction.locale, f"court.appeal.error.{error.reason.value}"))


def _require_guild(interaction: discord.Interaction, guild_scope: discord.Object) -> None:
    if interaction.guild_id != guild_scope.id:
        raise CitizenshipAccessError(AccessDeniedReason.WRONG_GUILD)


def _appeal_details(locale: discord.Locale, appeal: CourtAppeal) -> list[str]:
    rows = [
        message(locale, "court.appeal.title", id=str(appeal.case_id)),
        message(locale, "court.appeal.filed", date=discord.utils.format_dt(appeal.filed_at, style="f")),
    ]
    if appeal.source_url is None or appeal.closes_at is None:
        rows.append(message(locale, "court.appeal.awaiting_open"))
        return rows

    source = appeal.source_url.replace("<", "%3C").replace(">", "%3E")
    rows.extend((
        message(locale, "court.appeal.source", url=source),
        message(
            locale, "court.appeal.voting", round=str(appeal.round_number),
            date=discord.utils.format_dt(appeal.closes_at, style="f"),
        ),
        message(locale, "court.appeal.quorum", eligible=str(appeal.eligible_count), quorum=str(appeal.quorum)),
    ))
    if appeal.participants is not None and appeal.votes_to_cancel is not None:
        rows.append(message(
            locale, "court.appeal.certified_tally", participants=str(appeal.participants),
            votes=str(appeal.votes_to_cancel),
        ))
    if appeal.outcome is not None:
        rows.append(message(locale, f"court.appeal.outcome.{appeal.outcome.value.lower()}"))
    elif appeal.round_number == 2:
        rows.append(message(locale, "court.appeal.outcome.extended"))
    if appeal.resolved_at is not None:
        rows.append(message(locale, "court.appeal.resolved", date=discord.utils.format_dt(appeal.resolved_at, style="f")))
    return rows


async def _send_voter_page(
    interaction: discord.Interaction, case_id: int, snapshot: tuple[int, ...], page: int, navigate: Action,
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
        message(locale, "court.appeal.voters", id=str(case_id), count=str(len(snapshot)), page=str(page), pages=str(pages)),
        "```\n" + "\n".join(str(user_id) for user_id in ids) + "\n```", view=view,
    )


def add_appeal_commands(
    tree: app_commands.CommandTree, *, guild_scope: discord.Object, service: CourtAppealService,
) -> None:
    court = tree.get_command("court", guild=guild_scope)
    if not isinstance(court, app_commands.Group):
        raise ValueError("Register the court group before appeal commands")
    appeal = app_commands.Group(name="appeal", description=command_description("court.appeal"))

    @screen
    async def check_tally(click, case_id):
        async with _appeal_response(click):
            _require_guild(click, guild_scope)
            tally = await service.review_tally(click.guild_id, click.user.id, case_id)
            view = Actions(click)
            view.button("ui.certify", partial(confirm.callback, case_id=case_id, round_number=tally.round_number),
                        style=discord.ButtonStyle.success)
            await send_private_lines(click, message(
                click.locale, "court.appeal.recorded", id=str(case_id), round=str(tally.round_number),
                participants=str(tally.participants), votes=str(tally.votes_to_cancel),
            ), view=view)

    async def send_record(interaction, record):
        case_id = record.case_id
        view = Actions(interaction)
        view.button("ui.refresh", partial(show.callback, case_id=case_id))
        cases = court.get_command("case")
        if isinstance(cases, app_commands.Group):
            decision = cases.get_command("decision")
            view.button("ui.decision", partial(decision.callback, case_id=case_id), row=3)
        actions = await service.actions(interaction.guild_id, interaction.user.id, record)
        details = _appeal_details(interaction.locale, record)
        if actions.vote and record.source_url:
            view.add_item(discord.ui.Button(label=message(interaction.locale, "campaign.vote"),
                                            url=record.source_url, row=3))
        if actions.awaiting_signature:
            details.append(message(interaction.locale, "appeal.waiting"))
        if actions.manage:
            if record.source_url is None:
                async def preview_poll(click, number, url):
                    await confirm_action(click, message(click.locale, "appeal.check_link", id=number,
                                         link=discord.utils.escape_markdown(url)),
                                         partial(open_vote.callback, case_id=number, source_url=url))

                view.form("ui.open_poll", preview_poll, case_id,
                          Field("ui.source", 500, placeholder=message(interaction.locale, "ui.check_poll_link")))
            else:
                async def tally(click, identifier, participants, votes):
                    prompt = message(click.locale, "appeal.check_votes", id=identifier, n=record.round_number,
                                     total=participants, votes=votes, quorum=record.quorum)
                    await confirm_action(click, prompt, partial(record_tally.callback, case_id=identifier,
                                         round_number=record.round_number, participants=participants,
                                         votes_to_cancel=votes))

                view.button("ui.voters", partial(voters.callback, case_id=case_id))
                if actions.record:
                    view.form("ui.protocol", tally, case_id,
                              Field("ui.participants", 10, number=True,
                                    placeholder=message(interaction.locale, "ui.check_count")),
                              Field("ui.votes_cancel", 10, number=True))
                if actions.review:
                    view.button("ui.check_tally", partial(check_tally, case_id=case_id))
        await send_private_lines(interaction, *details, view=view)

    @appeal.command(name="file", description=command_description("court.appeal.file"))
    @app_commands.describe(case_id=command_description("court.case.id"))
    async def file(interaction: discord.Interaction, case_id: app_commands.Range[int, 1]) -> None:
        async with _appeal_response(interaction):
            _require_guild(interaction, guild_scope)
            record = await service.file(interaction.guild_id, interaction.user.id, case_id)
            await send_record(interaction, record)

    @appeal.command(name="open", description=command_description("court.appeal.open"))
    @app_commands.describe(
        case_id=command_description("court.case.id"), source_url=command_description("court.appeal.source_url"),
    )
    async def open_vote(
        interaction: discord.Interaction, case_id: app_commands.Range[int, 1],
        source_url: app_commands.Range[str, 1, 500],
    ) -> None:
        async with _appeal_response(interaction):
            _require_guild(interaction, guild_scope)
            record = await service.open(interaction.guild_id, interaction.user.id, case_id, source_url=source_url)
            await send_record(interaction, record)

    @appeal.command(name="voters", description=command_description("court.appeal.voters"))
    @app_commands.describe(
        case_id=command_description("court.case.id"), page=command_description("election.voters.page"),
    )
    @screen
    async def voters(
        interaction: discord.Interaction, case_id: app_commands.Range[int, 1], page: app_commands.Range[int, 1] = 1,
    ) -> None:
        async with _appeal_response(interaction):
            _require_guild(interaction, guild_scope)
            snapshot = await service.voters(interaction.guild_id, interaction.user.id, case_id)
            await _send_voter_page(interaction, case_id, snapshot, page, partial(voters.callback, case_id=case_id))

    @appeal.command(name="record", description=command_description("court.appeal.record"))
    @app_commands.describe(
        case_id=command_description("court.case.id"), round_number=command_description("court.appeal.round"),
        participants=command_description("court.appeal.participants"),
        votes_to_cancel=command_description("court.appeal.votes_to_cancel"),
    )
    async def record_tally(
        interaction: discord.Interaction, case_id: app_commands.Range[int, 1],
        round_number: app_commands.Range[int, 1, 2], participants: app_commands.Range[int, 0],
        votes_to_cancel: app_commands.Range[int, 0],
    ) -> None:
        async with _appeal_response(interaction):
            _require_guild(interaction, guild_scope)
            tally = await service.record(
                interaction.guild_id, interaction.user.id, case_id, round_number=round_number,
                participants=participants, votes_to_cancel=votes_to_cancel,
            )
            await send_private_lines(interaction, message(
                interaction.locale, "court.appeal.recorded", id=str(tally.case_id), round=str(tally.round_number),
                participants=str(tally.participants), votes=str(tally.votes_to_cancel),
            ))

    @appeal.command(name="confirm", description=command_description("court.appeal.confirm"))
    @app_commands.describe(case_id=command_description("court.case.id"), round_number=command_description("court.appeal.round"))
    async def confirm(
        interaction: discord.Interaction, case_id: app_commands.Range[int, 1], round_number: app_commands.Range[int, 1, 2],
    ) -> None:
        async with _appeal_response(interaction):
            _require_guild(interaction, guild_scope)
            record = await service.confirm(interaction.guild_id, interaction.user.id, case_id, round_number=round_number)
            await send_record(interaction, record)

    @appeal.command(name="show", description=command_description("court.appeal.show"))
    @app_commands.describe(case_id=command_description("court.case.id"))
    @screen
    async def show(interaction: discord.Interaction, case_id: app_commands.Range[int, 1]) -> None:
        async with _appeal_response(interaction):
            _require_guild(interaction, guild_scope)
            record = await service.show(interaction.guild_id, case_id)
            await send_record(interaction, record)

    court.add_command(appeal)
