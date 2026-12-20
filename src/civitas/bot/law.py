"""Discord commands for registering and reading revisions of RP laws and decrees."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

import discord
from discord import app_commands

from civitas.app.citizens import AccessDeniedReason, CitizenshipAccessError
from civitas.app.court_cases import CASE_STATEMENT_MAX_LENGTH
from civitas.app.law import (
    LAW_CODE_MAX_LENGTH,
    LAW_MAX_PAGE,
    LAW_PAGE_SIZE,
    LAW_TEXT_MAX_LENGTH,
    LAW_TITLE_MAX_LENGTH,
    ActKind,
    LawError,
    LawErrorReason,
    LawRevision,
    LawService,
)
from civitas.app.prosecutor import ProsecutorService

from .history import screen
from .controls import Actions, Field, Form, show_prompt
from .panel import defer_reply, via_menu
from .localization import command_description, message
from .responses import send_private_lines


_REGISTRY_ERRORS = {
    LawErrorReason.INVALID_CODE,
    LawErrorReason.INVALID_TITLE,
    LawErrorReason.INVALID_TEXT,
    LawErrorReason.REVISION_NOT_FOUND,
    LawErrorReason.INDEPENDENT_CONFIRMATION,
    LawErrorReason.OCCUPIED_EFFECTIVE_AT,
}


@asynccontextmanager
async def _law_response(interaction: discord.Interaction, *, registry: str) -> AsyncIterator[None]:
    await defer_reply(interaction)
    locale = interaction.locale
    try:
        yield
    except CitizenshipAccessError as error:
        await send_private_lines(interaction, message(locale, f"access.{error.reason.value}"))
    except LawError as error:
        namespace = registry if error.reason in _REGISTRY_ERRORS else "law"
        await send_private_lines(interaction, message(locale, f"{namespace}.error.{error.reason.value}"))


def _require_guild(interaction: discord.Interaction, guild_scope: discord.Object) -> None:
    if interaction.guild_id != guild_scope.id:
        raise CitizenshipAccessError(AccessDeniedReason.WRONG_GUILD)


def _escape(text: str) -> str:
    return discord.utils.escape_mentions(discord.utils.escape_markdown(text, ignore_links=False))


def _revision_row(locale: discord.Locale, revision: LawRevision) -> str:
    return message(
        locale, "law.row", code=_escape(revision.code), title=_escape(revision.title), revision_id=str(revision.id),
    )


def _revision_header(locale: discord.Locale, revision: LawRevision, *, registry: str) -> tuple[str, ...]:
    state = "confirmed" if revision.confirmed_at is not None else "pending"
    lines = (
        _revision_row(locale, revision),
        message(locale, f"{registry}.state.{state}"),
        message(locale, "law.effective_at", date=discord.utils.format_dt(revision.effective_at, style="f")),
        message(locale, "law.source", link=f"<{revision.source_url}>"),
    )
    if revision.correction_case_id is not None:
        return (*lines, message(locale, "law.correction_case", case_id=str(revision.correction_case_id)))
    return lines


async def _send_revision(interaction: discord.Interaction, revision: LawRevision, *, registry: str, view: Actions) -> None:
    # Keep each part under Discord's length limit even if every character is escaped or non-BMP.
    text_parts = (_escape(revision.text[start:start + 900]) for start in range(0, len(revision.text), 900))
    await send_private_lines(interaction, *_revision_header(interaction.locale, revision, registry=registry), *text_parts, view=view)


def add_law_commands(
    tree: app_commands.CommandTree, *, guild_scope: discord.Object, service: LawService, act_kind: ActKind = ActKind.LAW,
    prosecutor: ProsecutorService | None = None,
) -> None:
    registry = act_kind.value.lower()
    group = app_commands.Group(name=registry, description=command_description(registry))

    async def choose_accused(click, *, command, revision_id):
        view = Actions(click)
        users = discord.ui.UserSelect(placeholder=message(click.locale, "ui.defendant"))

        async def selected(pick):
            respondent = users.values[0]
            if not isinstance(respondent, discord.Member) or respondent.bot:
                await show_prompt(pick, message(pick.locale, "court.case.error.invalid_parties"))
                return

            async def charge(submission, occurred, statement):
                await command.callback(submission, respondent, revision_id, occurred, statement)

            await pick.response.send_modal(Form(pick, f"{message(pick.locale, 'ui.charge')} #{revision_id}", (
                Field("ui.occurred", 50, placeholder="2026-12-01T19:00:00+03:00"),
                Field("ui.facts", CASE_STATEMENT_MAX_LENGTH, paragraph=True),
            ), charge))

        users.callback = selected
        view.add_item(users)
        await show_prompt(click, message(click.locale, "ui.defendant"), view=view)

    async def actions(interaction, record):
        view = Actions(interaction)
        court = tree.get_command("court", guild=guild_scope)
        cases = court.get_command("case") if isinstance(court, app_commands.Group) else None
        if isinstance(cases, app_commands.Group) and record.confirmed_at is not None:
            command = "challenge" if act_kind == ActKind.LAW else "challenge_decree"
            view.form(f"ui.{command}", cases.get_command(command).callback, record.id,
                      Field("ui.standing", CASE_STATEMENT_MAX_LENGTH, paragraph=True))
            if act_kind == ActKind.LAW and prosecutor:
                current = await prosecutor.current(interaction.guild_id)
                if current and current.subject_user_id == interaction.user.id:
                    view.button("ui.charge", partial(choose_accused, command=cases.get_command("charge"),
                                                     revision_id=record.id))
        if record.confirmed_at is None and await service.can_confirm(interaction.guild_id, interaction.user.id, record):
            view.confirm("menu.sign_act", message(interaction.locale, "menu.sign_prompt", id=str(record.id)),
                         partial(confirm.callback, revision_id=record.id))
        view.button(f"ui.{registry}", list_effective.callback)
        return view

    @group.command(name="register", description=command_description(f"{registry}.register"))
    @app_commands.describe(
        code=command_description(f"{registry}.code"), title=command_description(f"{registry}.title"),
        text=command_description("law.text"), source_url=command_description(f"{registry}.source_url"),
        effective_at=command_description("law.effective_at"),
        correction_case_id=command_description("law.correction_case"),
    )
    async def register(
        interaction: discord.Interaction, code: app_commands.Range[str, 1, LAW_CODE_MAX_LENGTH],
        title: app_commands.Range[str, 1, LAW_TITLE_MAX_LENGTH], text: app_commands.Range[str, 1, LAW_TEXT_MAX_LENGTH],
        source_url: str, effective_at: str, correction_case_id: app_commands.Range[int, 1] | None = None,
    ) -> None:
        async with _law_response(interaction, registry=registry):
            _require_guild(interaction, guild_scope)
            correction = {"correction_case_id": correction_case_id} if correction_case_id is not None else {}
            revision = await service.register(
                interaction.guild_id, interaction.user.id, code=code, title=title, text=text, source_url=source_url,
                effective_at=effective_at, idempotency_key=str(interaction.id), **correction,
            )
            await send_private_lines(interaction, *_revision_header(interaction.locale, revision, registry=registry))

    @group.command(name="confirm", description=command_description(f"{registry}.confirm"))
    @app_commands.describe(revision_id=command_description(f"{registry}.revision_id"))
    async def confirm(interaction: discord.Interaction, revision_id: app_commands.Range[int, 1]) -> None:
        async with _law_response(interaction, registry=registry):
            _require_guild(interaction, guild_scope)
            revision = await service.confirm(interaction.guild_id, interaction.user.id, revision_id)
            await send_private_lines(interaction, *_revision_header(interaction.locale, revision, registry=registry))

    @group.command(name="show", description=command_description(f"{registry}.show"))
    @app_commands.describe(code=command_description(f"{registry}.code"), at=command_description(f"{registry}.at"))
    @screen
    async def show(
        interaction: discord.Interaction, code: app_commands.Range[str, 1, LAW_CODE_MAX_LENGTH], at: str | None = None,
    ) -> None:
        async with _law_response(interaction, registry=registry):
            _require_guild(interaction, guild_scope)
            record = await service.show(interaction.guild_id, code, at=at)
            await _send_revision(interaction, record, registry=registry, view=await actions(interaction, record))

    @group.command(name="revision", description=command_description(f"{registry}.revision"))
    @app_commands.describe(revision_id=command_description(f"{registry}.revision_id"))
    @screen
    async def revision(interaction: discord.Interaction, revision_id: app_commands.Range[int, 1]) -> None:
        async with _law_response(interaction, registry=registry):
            _require_guild(interaction, guild_scope)
            record = await service.revision(interaction.guild_id, interaction.user.id, revision_id)
            await _send_revision(interaction, record, registry=registry, view=await actions(interaction, record))

    @group.command(name="list", description=command_description(f"{registry}.list"))
    @app_commands.describe(page=command_description("law.page"))
    @screen
    async def list_effective(interaction: discord.Interaction, page: app_commands.Range[int, 1, LAW_MAX_PAGE] = 1) -> None:
        async with _law_response(interaction, registry=registry):
            _require_guild(interaction, guild_scope)
            revisions = await service.list_effective(interaction.guild_id, page=page)
            locale = interaction.locale
            view = Actions(interaction)
            view.select("ui.revision", (
                (r.id, f"#{r.id} · {r.code} · {r.title}") for r in revisions
            ), revision.callback)
            view.pages(list_effective.callback, page, len(revisions) == LAW_PAGE_SIZE and page < LAW_MAX_PAGE)
            if not revisions:
                await send_private_lines(interaction, message(locale, f"{registry}.list.empty", page=str(page)), view=view)
                return
            lines = [message(locale, f"{registry}.list.title", page=str(page))]
            lines.extend(_revision_row(locale, record) for record in revisions)
            if len(revisions) == LAW_PAGE_SIZE and page < LAW_MAX_PAGE and not via_menu(interaction):
                lines.append(message(locale, f"{registry}.list.next", page=str(page + 1)))
            await send_private_lines(interaction, *lines, view=view)

    tree.add_command(group, guild=guild_scope)
