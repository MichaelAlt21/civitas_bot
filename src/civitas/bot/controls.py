"""Private navigation and short forms shared by guild commands."""

import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from functools import partial

import discord

from .localization import message

Action = Callable[..., Awaitable[None]]
logger = logging.getLogger(__name__)


async def component_error(interaction: discord.Interaction, error: Exception) -> None:
    logger.warning("Discord component failed (%s)", type(error).__name__)
    send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
    await send(message(interaction.locale, "error.temporary"), ephemeral=True)


@dataclass(frozen=True)
class Field:
    key: str
    limit: int = 200
    paragraph: bool = False
    default: str | None = None
    placeholder: str | None = None
    number: bool = False
    required: bool = True
    label: str | None = None


class Form(discord.ui.Modal):
    def __init__(self, click: discord.Interaction, title: str, fields: tuple[Field, ...], action: Action):
        super().__init__(title=title, timeout=600)
        self.owner = (click.guild_id, click.user.id)
        self.action = action
        self.inputs = []
        for field in fields:
            item = discord.ui.TextInput(
                style=discord.TextStyle.paragraph if field.paragraph else discord.TextStyle.short,
                max_length=field.limit, required=field.required, default=field.default, placeholder=field.placeholder,
            )
            self.inputs.append((field, item))
            self.add_item(discord.ui.Label(text=field.label or message(click.locale, field.key), component=item))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return self.owner == (interaction.guild_id, interaction.user.id)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        values = []
        for field, item in self.inputs:
            text = item.value.strip()
            if (field.required and not text) or len(text) > field.limit or (
                field.number and not (text.isascii() and text.isdecimal())
            ):
                await interaction.response.send_message(
                    message(interaction.locale, "ui.invalid", field=field.label or message(interaction.locale, field.key)),
                    ephemeral=True,
                )
                return
            values.append(int(text) if field.number else text)
        await self.action(interaction, *values)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await component_error(interaction, error)


class Actions(discord.ui.View):
    """Attach controls to one reply. Callbacks always use the new interaction."""

    def __init__(self, interaction: discord.Interaction, *, public: bool = False):
        super().__init__(timeout=600)
        self.locale = interaction.locale
        self.guild_id = interaction.guild_id
        self.owner_id = None if public else interaction.user.id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.guild_id == self.guild_id and self.owner_id in (None, interaction.user.id)

    async def on_error(self, interaction, error, item):
        await component_error(interaction, error)

    def button(self, key: str, action: Action, *, style=discord.ButtonStyle.secondary, row=1) -> None:
        button = discord.ui.Button(label=message(self.locale, key), style=style, row=row)
        button.callback = action
        self.add_item(button)

    def select(self, key: str, options: Iterable[tuple[int, str]], action: Action, *,
               descriptions: dict[int, str] | None = None) -> None:
        choices = {str(identifier): " ".join(label.split()) for identifier, label in options}
        if not choices:
            return
        menu = discord.ui.Select(
            placeholder=message(self.locale, key), row=0,
            options=[
                discord.SelectOption(
                    label=label if len(label) <= 50 else label[:49] + "…", value=value,
                    description=descriptions[int(value)][:100] if descriptions else None,
                )
                for value, label in choices.items()
            ],
        )

        async def choose(click: discord.Interaction) -> None:
            if len(menu.values) != 1 or menu.values[0] not in choices:
                await click.response.send_message(message(click.locale, "error.temporary"), ephemeral=True)
                return
            await action(click, int(menu.values[0]))

        menu.callback = choose
        self.add_item(menu)

    def pages(self, action: Action, page: int, more: bool) -> None:
        if page > 1:
            self.button("guide.previous", partial(action, page=page - 1))
        if more:
            self.button("guide.next", partial(action, page=page + 1))

    def confirm(self, key: str, prompt: str, action: Action) -> None:
        self.button(key, partial(confirm_action, prompt=prompt, action=action), style=discord.ButtonStyle.primary)

    def form(self, key: str, action: Action, identifier: int, *fields: Field,
             style=discord.ButtonStyle.primary) -> None:
        async def open_form(click: discord.Interaction) -> None:
            suffix = f" #{identifier}"
            title = message(click.locale, key)[:45 - len(suffix)] + suffix

            async def submit(submission, *values):
                await action(submission, identifier, *values)

            await click.response.send_modal(Form(click, title, fields, submit))

        self.button(key, open_form, style=style)


async def private_panel(click: discord.Interaction, prompt: str, view: Actions) -> None:
    options = dict(view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    if len(prompt.encode("utf-16-le")) <= 4000:
        await click.response.send_message(prompt, **options)
    else:
        # A full ruling or a large slate can exceed the plain message limit.
        await click.response.send_message(embed=discord.Embed(description=prompt), **options)


async def confirm_action(click: discord.Interaction, prompt: str, action: Action) -> None:
    confirmation = Actions(click)

    async def confirm(confirm_click):
        if confirmation.is_finished():
            return
        confirmation.stop()
        await action(confirm_click)
        await click.edit_original_response(view=None)

    async def cancel(cancel_click):
        if confirmation.is_finished():
            return
        confirmation.stop()
        await cancel_click.response.edit_message(
            content=message(cancel_click.locale, "confirmation.cancelled"), embed=None, view=None,
        )

    confirmation.button("ui.confirm", confirm, style=discord.ButtonStyle.primary)
    confirmation.button("confirmation.cancel", cancel)
    await private_panel(click, prompt, confirmation)
