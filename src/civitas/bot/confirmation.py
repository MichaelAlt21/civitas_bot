"""Private, actor-bound Discord confirmation for an idempotent operation."""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import uuid4

import discord

from .graphics import cards_enabled
from .localization import message
from .history import bind, inherit
from .controls import navigation
from .panel import private_source, replacement

logger = logging.getLogger(__name__)
_NO_MENTIONS = discord.AllowedMentions.none()


@dataclass(frozen=True)
class OperationResult:
    text: str
    view: discord.ui.View


class OperationConfirmation(discord.ui.View):
    def __init__(
        self,
        *,
        guild_id: int,
        actor_id: int,
        locale: discord.Locale,
        commit: Callable[[discord.Interaction, str], Awaitable[str | OperationResult]],
        message_prefix: str = "confirmation",
    ) -> None:
        super().__init__(timeout=120)
        self._guild_id = guild_id
        self._actor_id = actor_id
        self._locale = locale
        self._commit = commit
        self._message_prefix = message_prefix
        self._idempotency_key = uuid4().hex
        self._cards = False
        self._processing = False
        self._submitted = False
        self._prompt: discord.InteractionMessage | None = None
        self._expired_view: discord.ui.View | None = None
        self.confirm.label = self._message(locale, "confirm")
        self.cancel.label = self._message(locale, "cancel")

    def _message(self, locale: discord.Locale, suffix: str) -> str:
        return message(locale, f"{self._message_prefix}.{suffix}")

    def _body(self, text: str, *, prompt=False) -> dict:
        if not self._cards:
            return {"content": text}
        title = message(self._locale, "art.setup" if prompt else "art.result")
        return {"embed": discord.Embed(title=title, description=text, colour=0xD9B66F if prompt else 0x5794BB)}

    async def show(self, interaction: discord.Interaction, prompt: str) -> None:
        self._cards = cards_enabled(interaction)
        self._expired_view = navigation(interaction)
        bind(interaction, self, row=0, can_leave=self._can_leave_preview)
        self._prompt = await interaction.edit_original_response(**replacement(
            **self._body(prompt, prompt=True), view=self,
        ))

    def _can_leave_preview(self) -> bool:
        return not self._processing and not self._submitted

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild_id == self._guild_id and interaction.user.id == self._actor_id:
            inherit(self, interaction)
            return True
        await interaction.response.send_message(
            self._message(interaction.locale, "wrong_actor"), ephemeral=True
        )
        return False

    async def _begin_action(self, interaction: discord.Interaction, *, cancelling: bool) -> bool:
        if self.is_finished():
            suffix = "expired"
        elif self._processing:
            suffix = "processing"
        elif cancelling and self._submitted:
            suffix = "retry"
        else:
            self._processing = True
            return True
        if private_source(interaction):
            # A second click must not overwrite the receipt from the first.
            if suffix == "retry":
                await interaction.response.edit_message(**self._body(self._message(interaction.locale, suffix)), view=self)
            else:
                await interaction.response.defer()
        else:
            await interaction.response.send_message(self._message(interaction.locale, suffix), ephemeral=True)
        return False

    @discord.ui.button(style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._begin_action(interaction, cancelling=False):
            return
        try:
            await interaction.response.defer()
            self._submitted = True
            reply = await self._commit(interaction, self._idempotency_key)
            view = None
            if isinstance(reply, OperationResult):
                reply, view = reply.text, reply.view
            await interaction.edit_original_response(
                **self._body(reply), view=navigation(interaction, view), allowed_mentions=_NO_MENTIONS,
            )
            self.stop()
        finally:
            self._processing = False

    @discord.ui.button(style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._begin_action(interaction, cancelling=True):
            return
        try:
            await interaction.response.edit_message(
                **self._body(self._message(interaction.locale, "cancelled")), view=navigation(interaction)
            )
            self.stop()
        finally:
            self._processing = False

    async def on_timeout(self) -> None:
        if self._prompt is None or self._processing:
            return
        try:
            await self._prompt.edit(**self._body(self._message(self._locale, "expired")), view=self._expired_view)
        except discord.HTTPException as error:
            logger.warning("Не удалось обновить подтверждение операции (HTTP %s)", error.status)

    async def on_error(
        self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item
    ) -> None:
        logger.error("Ошибка подтверждения операции (%s)", type(error).__name__)
        if self._submitted:
            reply = self._message(interaction.locale, "retry")
        else:
            reply = message(interaction.locale, "error.temporary")
        try:
            if private_source(interaction) and not self.is_finished():
                # Keep the original confirmation and its idempotency key for retries.
                edit = interaction.edit_original_response if interaction.response.is_done() else interaction.response.edit_message
                await edit(**replacement(**self._body(reply), view=self))
            elif interaction.response.is_done():
                await interaction.followup.send(reply, ephemeral=True)
            else:
                await interaction.response.send_message(reply, ephemeral=True)
        except discord.HTTPException as response_error:
            logger.warning("Discord не принял ответ Civitas (HTTP %s)", response_error.status)
