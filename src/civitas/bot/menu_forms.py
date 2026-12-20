"""Turn registered command parameters into localized Discord forms."""

import inspect
from typing import get_origin

import discord
from discord import app_commands

from .history import inherit
from .controls import Actions, component_error, confirm_action, show_prompt
from .localization import message

Option = discord.AppCommandOptionType


def _translated(locale, localized, fallback):
    if localized and "key" in localized.extras:
        return message(locale, localized.extras["key"])
    return fallback


def description(locale, command):
    return _translated(locale, command._locale_description, command.description)


def _prompt(locale, parameter):
    return _translated(locale, parameter.locale_description, parameter.description)


def _input(locale, param, previous):
    select = dict(required=param.required, min_values=int(param.required), max_values=1)
    if param.type == Option.user:
        return discord.ui.UserSelect(**select)
    if param.type == Option.role:
        return discord.ui.RoleSelect(**select)
    if param.type == Option.channel:
        return discord.ui.ChannelSelect(channel_types=param.channel_types, **select)
    if param.type == Option.boolean or param.choices:
        if param.type == Option.boolean:
            options = [
                discord.SelectOption(label=message(locale, "menu.yes"), value="yes"),
                discord.SelectOption(label=message(locale, "menu.no"), value="no"),
            ]
        else:
            options = [
                discord.SelectOption(label=_translated(locale, c._locale_name, c.name), value=str(c.value))
                for c in param.choices
            ]
        return discord.ui.Select(options=options, **select)
    numeric = param.type == Option.integer
    limit = 20 if numeric else min(param.max_value or 4000, 4000)
    paragraph = not numeric and param.name in {"statement", "text", "requirements", "terms", "proof",
                                               "evidence", "tally", "candidates", "activity"}
    return discord.ui.TextInput(
        style=discord.TextStyle.paragraph if paragraph else discord.TextStyle.short,
        min_length=None if numeric else param.min_value, max_length=limit, required=param.required,
        default=previous, placeholder="2027-01-15T19:00:00+03:00" if param.name.endswith("_at") else None,
    )


def _read(interaction, command, param, item):
    if isinstance(item, discord.ui.TextInput):
        raw = item.value.strip()
    else:
        raw = item.values[0] if item.values else None
    if raw is None or raw == "":
        if param.required:
            raise ValueError
        return param.default
    if param.choices:
        choice = next((c for c in param.choices if str(c.value) == raw), None)
        if choice is None:
            raise ValueError
        annotation = inspect.get_annotations(command.callback, eval_str=True)[param.name]
        return choice if get_origin(annotation) is app_commands.Choice else choice.value
    if param.type == Option.boolean:
        if raw not in ("yes", "no"):
            raise ValueError
        return raw == "yes"
    if param.type in (Option.user, Option.role, Option.channel):
        if param.type == Option.channel and isinstance(raw, app_commands.AppCommandChannel):
            raw = raw.resolve()
        expected = {Option.user: discord.Member, Option.role: discord.Role, Option.channel: discord.TextChannel}
        if not isinstance(raw, expected[param.type]) or raw.guild.id != interaction.guild_id:
            raise ValueError
        return raw
    if param.type == Option.integer:
        if not (raw.isascii() and raw.isdecimal() and len(raw) <= 20):
            raise ValueError
        value = size = int(raw)
        if value > 2**53 - 1:
            raise ValueError
    elif param.type == Option.string:
        value, size = raw, len(raw)
    else:
        raise ValueError
    if param.min_value is not None and size < param.min_value:
        raise ValueError
    if param.max_value is not None and size > param.max_value:
        raise ValueError
    return value


def form_button(view, key, command, **bound):
    """Open the regular command form with the current object already selected."""
    async def open_form(click):
        await click.response.send_modal(CommandForm(click, command, command.callback, bound=bound))

    view.button(key, open_form, style=discord.ButtonStyle.primary)


class CommandForm(discord.ui.Modal):
    """Each page belongs to one actor. Only a final, valid page can dispatch a command."""

    def __init__(self, interaction, command, run, *, offset=0, saved=None, retry=None, bound=None):
        self.command = command
        self.run = run
        self.owner = (interaction.guild_id, interaction.user.id)
        self.trail = getattr(interaction, "extras", {}).get("trail", ())
        self.saved = saved or {}
        self.offset = offset
        self.bound = bound or {}
        self.parameters = [p for p in command.parameters if p.name not in self.bound]
        self.pages = (len(self.parameters) + 4) // 5
        self.label = description(interaction.locale, command)
        suffix = f" · {offset // 5 + 1}/{self.pages}" if self.pages > 1 else ""
        title = self.label if len(self.label + suffix) <= 45 else self.label[:44 - len(suffix)] + "…"
        super().__init__(timeout=600, title=title + suffix)
        self.fields = []
        for param in self.parameters[offset:offset + 5]:
            item = _input(interaction.locale, param, (retry or {}).get(param.name))
            text = _prompt(interaction.locale, param)
            label = text if len(text) <= 45 else text[:44] + "…"
            self.add_item(discord.ui.Label(text=label, description=text if label != text else None, component=item))
            self.fields.append((param, item))

    async def interaction_check(self, interaction):
        return (interaction.guild_id, interaction.user.id) == self.owner

    async def on_error(self, interaction, error):
        await component_error(interaction, error)

    async def _resume(self, interaction, prompt, button, **state):
        view = Actions(interaction)

        async def resume(click):
            await click.response.send_modal(CommandForm(click, self.command, self.run, bound=self.bound, **state))

        view.button(button, resume, style=discord.ButtonStyle.primary)
        await show_prompt(interaction, prompt, view=view)

    async def on_submit(self, interaction):
        inherit(self, interaction)
        values = self.bound | self.saved
        for param, field in self.fields:
            try:
                values[param.name] = _read(interaction, self.command, param, field)
            except ValueError:
                retry = {p.name: item.value for p, item in self.fields if isinstance(item, discord.ui.TextInput)}
                await self._resume(
                    interaction, message(interaction.locale, "ui.invalid", field=_prompt(interaction.locale, param)),
                    "menu.retry", offset=self.offset, saved=self.saved, retry=retry,
                )
                return
        if self.offset + 5 < len(self.parameters):
            step = message(interaction.locale, "menu.step", step=str(self.offset // 5 + 2), count=str(self.pages))
            await self._resume(interaction, f"**{self.label}**\n{step}", "menu.continue",
                               offset=self.offset + 5, saved=values)
            return

        async def dispatch(click):
            await self.run(click, **values)

        name = self.command.qualified_name
        if name == "court appeal open":
            prompt = message(interaction.locale, "appeal.check_link", id=values["case_id"],
                             link=discord.utils.escape_markdown(values["source_url"]))
            await confirm_action(interaction, prompt, dispatch)
        elif name == "court appeal record":
            await confirm_action(interaction, message(interaction.locale, "appeal.verify", **values), dispatch)
        elif name in {"admin setup role", "admin setup report_channel"} and not (values.get("role") or values.get("channel")):
            await confirm_action(interaction, self.label + "\n" + message(interaction.locale, "menu.clear"), dispatch)
        else:
            await dispatch(interaction)
