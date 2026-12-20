from __future__ import annotations

import asyncio
import logging
from functools import partial
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import discord
from discord import app_commands

from civitas.app.citizens import CitizensService, CitizenshipAccessError
from civitas.domain.citizens import CitizenStatus
from civitas.domain.ledger import LedgerError, LedgerErrorReason

from .history import screen
from .controls import Actions, show_prompt
from .panel import defer_reply, replacement
from .graphics import cards_enabled, document
from .responses import proportion_bar, send_private_lines
from .guide import show_guide
from .localization import CommandTranslator, command_description, language_for_locale, message
from .menu import show_menu
from .portraits import passport_images
from .property_library import listing_name
from .wallet import add_wallet_commands

if TYPE_CHECKING:
    from civitas.app.agenda import AgendaService
    from civitas.app.profile import ProfileService
    from civitas.app.wallet import WalletService

logger = logging.getLogger(__name__)


async def _report_interaction_error(interaction: discord.Interaction, error: Exception) -> None:
    if isinstance(error, LedgerError) and error.reason in (LedgerErrorReason.ECONOMY_READ_ONLY, LedgerErrorReason.IN_CUSTODY):
        reply = message(interaction.locale, f"wallet.error.{error.reason.value}")
    else:
        logger.error("Ошибка выполнения команды Civitas (%s)", type(error).__name__)
        reply = message(interaction.locale, "error.temporary")
    try:
        await show_prompt(interaction, reply, deferred=interaction.response.is_done())
    except discord.HTTPException as response_error:
        logger.warning("Discord не принял ответ Civitas (HTTP %s)", response_error.status)


async def _register_citizen(service: CitizensService, interaction: discord.Interaction) -> None:
    await defer_reply(interaction)
    locale = interaction.locale
    try:
        result = await service.register(interaction.guild_id, interaction.user.id)
    except CitizenshipAccessError as error:
        reply = message(locale, f"access.{error.reason.value}")
    except LedgerError as error:
        if error.reason != LedgerErrorReason.ECONOMY_READ_ONLY:
            raise
        reply = message(locale, "wallet.error.economy_read_only")
    else:
        reply = message(
            locale,
            "registration.result",
            outcome=message(locale, f"registration.{result.outcome.value}"),
            status=message(locale, f"status.{result.citizen.status.value.lower()}"),
        )
    if cards_enabled(interaction):
        await send_private_lines(interaction, reply, title=message(locale, "menu.hub"))
    else:
        await show_prompt(interaction, reply, deferred=True)


class _RegistrationView(discord.ui.View):
    def __init__(self, service: CitizensService, opening: discord.Interaction, open_guide) -> None:
        super().__init__(timeout=120)
        self._service = service
        self._opening = opening
        self._open_guide = open_guide
        self.guide_button.label = message(opening.locale, "guide.title")
        self.register_button.label = message(opening.locale, "start.register_button")

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild_id == self._opening.guild_id and interaction.user.id == self._opening.user.id:
            return True
        await interaction.response.send_message(message(interaction.locale, "start.registration_owner_only"), ephemeral=True)
        return False

    @discord.ui.button(style=discord.ButtonStyle.primary)
    async def register_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.stop()
        await _register_citizen(self._service, interaction)

    @discord.ui.button(style=discord.ButtonStyle.secondary)
    async def guide_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.stop()
        await self._open_guide(interaction)

    async def on_timeout(self) -> None:
        try:
            await self._opening.edit_original_response(view=None)
        except discord.HTTPException as error:
            logger.warning("Не удалось скрыть кнопку регистрации (HTTP %s)", error.status)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        await _report_interaction_error(interaction, error)


class CivitasBot(discord.Client):
    def __init__(
        self,
        *,
        citizens_service: CitizensService,
        guild_id: int,
        sync_roles: bool = False,
        wallet_service: WalletService | None = None,
        currency_symbol: str = "₵",
        profile_service: ProfileService | None = None,
        agenda_service: AgendaService | None = None,
        track_membership: bool = False,
    ) -> None:
        intents = discord.Intents.none()
        intents.guilds = sync_roles or track_membership
        intents.members = track_membership
        super().__init__(
            intents=intents,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.guild_scope = discord.Object(id=guild_id)
        self._citizens_service = citizens_service
        self._wallet_service = wallet_service
        self._symbol = currency_symbol
        self.tree = app_commands.CommandTree(self)
        self._command_ids: dict[str, int] = {}
        self._menus: dict[tuple[int, int], discord.Interaction] = {}
        self.guide_staff: dict[str, frozenset[int]] = {}
        self.agenda_service = agenda_service
        self._add_citizen_commands(citizens_service, profile_service)
        if wallet_service is not None:
            add_wallet_commands(
                self.tree,
                guild_scope=self.guild_scope,
                wallet_service=wallet_service,
                currency_symbol=currency_symbol,
            )

    async def _replace_previous_menu(self, opening: discord.Interaction) -> None:
        # A fresh slash command requires its own response. Retire only our
        # previous private /menu in this channel, after the new one succeeded.
        key = (opening.user.id, opening.channel_id)
        previous = self._menus.get(key)
        if previous and previous.id >= opening.id:
            if previous.id == opening.id:
                return
            previous = opening  # A newer command finished rendering first.
        else:
            self._menus[key] = opening
            identifier = opening.id

            def forget():
                active = self._menus.get(key)
                if active and active.id == identifier:
                    del self._menus[key]

            lifetime = (opening.expires_at - discord.utils.utcnow()).total_seconds()
            asyncio.get_running_loop().call_later(max(0, lifetime), forget)
        if previous and not previous.is_expired():
            try:
                await previous.delete_original_response()
            except discord.HTTPException as error:
                logger.debug("Previous menu unavailable (HTTP %s)", error.status)

    async def setup_hook(self) -> None:
        await self.tree.set_translator(CommandTranslator())
        synced = await self.tree.sync(guild=self.guild_scope)
        self._command_ids = {command.name: command.id for command in synced}

    async def on_raw_member_remove(self, payload: discord.RawMemberRemoveEvent) -> None:
        if not self.intents.members or payload.guild_id != self.guild_scope.id:
            return
        await self._citizens_service.mark_departed(
            payload.guild_id, payload.user.id, observed_at=datetime.now(UTC),
            actor_discord_user_id=self.user.id if self.user is not None else None,
        )

    def _add_citizen_commands(self, service: CitizensService, profile_service: ProfileService | None) -> None:
        citizen = app_commands.Group(name="citizen", description=command_description("citizen"))
        self.tree.add_command(citizen, guild=self.guild_scope)

        @self.tree.command(
            name="start", description=command_description("start"), guild=self.guild_scope
        )
        async def start(interaction: discord.Interaction) -> None:
            await defer_reply(interaction)
            try:
                await service.authorize(interaction.guild_id, interaction.user.id)
            except CitizenshipAccessError as error:
                await interaction.edit_original_response(**replacement(
                    content=message(interaction.locale, f"access.{error.reason.value}"),
                ))
                return
            await interaction.edit_original_response(**replacement(
                content=message(interaction.locale, "start.welcome"),
                view=_RegistrationView(service, interaction, help_command.callback),
            ))

        @citizen.command(name="register", description=command_description("register"))
        async def register(interaction: discord.Interaction) -> None:
            await _register_citizen(service, interaction)

        @self.tree.command(
            name="profile", description=command_description("profile"), guild=self.guild_scope
        )
        @screen
        async def profile(interaction: discord.Interaction) -> None:
            await defer_reply(interaction)
            try:
                details = None
                if profile_service is None:
                    record = await service.get_profile(interaction.guild_id, interaction.user.id)
                else:
                    details = await profile_service.get_profile(interaction.guild_id, interaction.user.id)
                    record = details.citizen if details else None
            except CitizenshipAccessError as error:
                await show_prompt(
                    interaction, message(interaction.locale, f"access.{error.reason.value}"), deferred=True
                )
                return

            locale = interaction.locale
            if record is None:
                reply = message(locale, "profile.missing")
            else:
                status = message(locale, f"status.{record.status.value.lower()}")
                registered = record.joined_at.astimezone(UTC).strftime("%d.%m.%Y")
                reply = message(locale, "profile.registry", number=f"{record.id:06d}", date=registered)
                reply += "\n" + message(locale, "profile.status", status=status)
            primary = ""
            if details is not None:
                occupation = details.occupation
                job = occupation.job_ru if language_for_locale(locale) == "ru" else occupation.job_en
                role = details.main_role()
                primary = message(locale, role) if role else job or ""
                roles = [message(locale, f"profile.office.{office.value.lower()}") for office in details.offices]
                if occupation.judge:
                    roles.append(message(locale, "desk.judge"))
                if occupation.prosecutor:
                    roles.append(message(locale, "desk.prosecutor"))
                if details.companies:
                    roles.append(message(locale, "profile.owner"))
                if job and not (details.offices or occupation.judge or occupation.prosecutor):
                    roles.append(job)
                sections = (
                    ("offices", roles),
                    ("companies", details.companies),
                    ("assets", tuple(listing_name(name, locale) for name in details.assets)),
                )
                for key, values in sections:
                    shown = ", ".join(discord.utils.escape_markdown(name) for name in values) or message(locale, "profile.none")
                    reply += "\n" + message(locale, f"profile.{key}", values=shown)
            if not cards_enabled(interaction):
                await show_prompt(interaction, reply, deferred=True)
                return
            if record is None:
                view = Actions(interaction)
                view.confirm("start.register_button", message(locale, "command.register.description"), register.callback)
                await send_private_lines(interaction, reply, view=view)
                return
            avatar, emblem = await passport_images(interaction)
            card_status = message(locale, "art.inactive") if record.status == CitizenStatus.LEFT else status
            fields = (
                (message(locale, "art.identity"), card_status),
                (message(locale, "art.date"), registered),
                (message(locale, "art.office"), primary or "—"),
            )
            view = Actions(interaction)
            if self._wallet_service and record.status == CitizenStatus.VERIFIED:
                from civitas.app.wallet import WalletError
                try:
                    amount = await self._wallet_service.balance(interaction.guild_id, interaction.user.id)
                except (CitizenshipAccessError, LedgerError, WalletError):
                    pass
                else:
                    reply = f"**{message(locale, 'ui.balance')}   ·   {amount} {self._symbol}**\n" + reply
            if details:
                for term in details.terms:
                    duration = (term.ends_at - term.starts_at) // timedelta(seconds=1)
                    elapsed = (datetime.now(UTC) - term.starts_at) // timedelta(seconds=1)
                    reply += f"\n{message(locale, 'art.term')}  ·  {discord.utils.format_dt(term.ends_at, 'R')}\n"
                    reply += proportion_bar(max(0, min(elapsed, duration)), duration)
            for root, name, key in (("wallet", "history", "ui.history"), ("company", "info", "menu.company"),
                                    ("assets", "mine", "ui.owned"), ("assets", "homes", "home.title"),
                                    ("jobs", "list", "ui.jobs")):
                group = self.tree.get_command(root, guild=self.guild_scope)
                if group and group.get_command(name):
                    view.button(key, group.get_command(name).callback)
            jobs = self.tree.get_command("jobs", guild=self.guild_scope)
            if jobs and (quick := jobs.get_command("quick")):
                view.button("dice.title", quick.callback, style=discord.ButtonStyle.success, row=3)
            await send_private_lines(
                interaction, reply, title=message(locale, "art.passport"), view=view,
                draw=partial(document, locale, "passport", record.id, interaction.user.display_name, fields, avatar, emblem=emblem),
            )

        @self.tree.command(name="menu", description=command_description("menu"), guild=self.guild_scope)
        async def menu(interaction: discord.Interaction) -> None:
            await show_menu(interaction, self.tree, self.guild_scope, self.guide_staff, self.agenda_service)
            if (getattr(interaction, "type", None) is discord.InteractionType.application_command
                    and interaction.guild_id == self.guild_scope.id):
                await self._replace_previous_menu(interaction)

        @self.tree.command(name="help", description=command_description("help"), guild=self.guild_scope)
        async def help_command(interaction: discord.Interaction) -> None:
            await show_guide(interaction, self.tree, self.guild_scope, self._command_ids, self.guide_staff)

        @self.tree.error
        async def report_error(
            interaction: discord.Interaction, error: app_commands.AppCommandError
        ) -> None:
            await _report_interaction_error(interaction, getattr(error, "original", error))


def create_bot(
    *,
    citizens_service: CitizensService,
    guild_id: int,
    sync_roles: bool = False,
    wallet_service: WalletService | None = None,
    currency_symbol: str = "₵",
    profile_service: ProfileService | None = None,
    agenda_service: AgendaService | None = None,
    track_membership: bool = False,
) -> CivitasBot:
    return CivitasBot(
        citizens_service=citizens_service,
        guild_id=guild_id,
        sync_roles=sync_roles,
        wallet_service=wallet_service,
        currency_symbol=currency_symbol,
        profile_service=profile_service,
        agenda_service=agenda_service,
        track_membership=track_membership,
    )
