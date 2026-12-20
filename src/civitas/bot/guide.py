"""Interactive directory of player commands installed in the current guild."""

import discord
from discord import app_commands

from .controls import component_error
from .history import bind, inherit, remember
from .panel import reply
from .localization import message


_SECTIONS = {
    "citizen": {"menu", "start", "citizen", "profile", "help"},
    "city": {"city"},
    "wallet": {"wallet"},
    "jobs": {"jobs", "work"},
    "market": {"market", "company", "assets"},
    "government": {"government", "election", "treasury", "contracts"},
    "court": {"court", "prosecutor", "law", "decree"},
}
_PAGE_SIZE = 8
# Only direct, read-only entry points. Each still checks access on the current interaction.
_SHORTCUTS = {
    "city": {"city projects": "projects", "city paper": "paper", "city towers": "towers",
             "city history": "history_lane", "city chronicle": "chronicle"},
    "citizen": {"menu": "home", "profile": "profile"},
    "wallet": {"wallet balance": "balance", "wallet history": "history"},
    "jobs": {"jobs list": "jobs", "jobs careers": "careers", "work list": "work", "work mine": "work_mine"},
    "market": {"market list": "offers", "market order": "orders", "assets catalog": "catalog",
               "assets mine": "owned", "assets resale": "resale"},
    "government": {"election results": "results", "treasury budget": "budget", "contracts list": "contracts"},
    "court": {"court case list": "cases", "law list": "law", "decree list": "decree"},
    "staff": {"jobs staff review": "queue", "election commission active": "active"},
}


def staff_scope(name: str) -> str | None:
    """Use the same visibility rule in the command directory and the interactive menu."""
    if name in {"court appeal open", "court appeal record", "court appeal voters", "court appeal confirm"}:
        return "election commission"
    words = name.split()
    if words[0] == "admin" or len(words) > 2 and words[1] in {"staff", "commission"}:
        return " ".join(words[:2])
    return None


class CommandGuide(discord.ui.View):
    def __init__(self, commands, command_ids, locale, office_commands, *, owner=None):
        super().__init__(timeout=600)
        self.locale = locale
        self.owner = owner
        self.sections = {}
        self.shortcuts = {}
        self.buttons = []
        for section, roots in {**_SECTIONS, "staff": set()}.items():
            rows = []
            for command in commands:
                words = command.qualified_name.split()
                restricted = staff_scope(command.qualified_name)
                if restricted:
                    if section != "staff" or restricted not in office_commands:
                        continue
                elif words[0] not in roots:
                    continue
                command_id = command_ids.get(words[0])
                name = command.qualified_name
                if name in _SHORTCUTS.get(section, {}):
                    self.shortcuts[name] = command.callback
                link = f"</{name}:{command_id}>" if command_id else f"`/{name}`"
                description = command.description
                localized = command._locale_description
                if localized and "key" in localized.extras:
                    description = message(locale, localized.extras["key"])
                rows.append(f"{link} — {description}")
            if rows:
                self.sections[section] = rows
        self.section = next(iter(self.sections))
        self.page = 0
        self.choose.placeholder = message(locale, "guide.choose")
        self.choose.options = [
            discord.SelectOption(label=message(locale, f"guide.{key}"), value=key)
            for key in self.sections
        ]
        self.previous.label = message(locale, "guide.previous")
        self.forward.label = message(locale, "guide.next")

    async def interaction_check(self, interaction):
        if self.owner != (interaction.guild_id, interaction.user.id):
            return False
        inherit(self, interaction)
        return True

    async def on_error(self, interaction, error, item):
        await component_error(interaction, error)

    def render(self):
        for button in self.buttons:
            self.remove_item(button)
        self.buttons.clear()
        for name, key in _SHORTCUTS.get(self.section, {}).items():
            callback = self.shortcuts.get(name)
            if callback is None:
                continue
            button = discord.ui.Button(
                label=message(self.locale, f"ui.{key}"), style=discord.ButtonStyle.primary, row=2,
            )
            button.callback = callback
            self.add_item(button)
            self.buttons.append(button)
        if self.section != "citizen" and "menu" in self.shortcuts:
            home = discord.ui.Button(label=message(self.locale, "ui.home"), emoji="🏠", row=3)
            home.callback = self.shortcuts["menu"]
            self.add_item(home)
            self.buttons.append(home)
        rows = self.sections[self.section]
        start = self.page * _PAGE_SIZE
        pages = (len(rows) + _PAGE_SIZE - 1) // _PAGE_SIZE
        self.previous.disabled = self.page == 0
        self.forward.disabled = self.page + 1 >= pages
        for option in self.choose.options:
            option.default = option.value == self.section
        embed = discord.Embed(
            title=message(self.locale, "guide.title"),
            description=message(self.locale, "guide.intro"),
            colour=discord.Colour.blurple(),
        )
        embed.add_field(name=message(self.locale, f"guide.{self.section}"),
                        value="\n".join(rows[start:start + 4]), inline=False)
        rest = rows[start + 4:start + _PAGE_SIZE]
        if rest:
            embed.add_field(name="\u200b", value="\n".join(rest), inline=False)
        embed.set_footer(text=f"{self.page + 1} / {pages}")
        return embed

    async def update(self, interaction):
        if getattr(self, "trail", ()):
            interaction.extras["trail"] = self.trail[:-1]
        await interaction.response.edit_message(embed=self.panel(interaction), view=self)

    def panel(self, interaction):
        remember(interaction, _reopen, self.section, self.page)
        embed = self.render()
        before = len(self.children)
        bind(interaction, self, row=3)
        self.buttons.extend(self.children[before:])
        return embed

    @discord.ui.select()
    async def choose(self, interaction, select):
        self.section = select.values[0]
        self.page = 0
        await self.update(interaction)

    @discord.ui.button(style=discord.ButtonStyle.secondary)
    async def previous(self, interaction, button):
        self.page = max(0, self.page - 1)
        await self.update(interaction)

    @discord.ui.button(style=discord.ButtonStyle.secondary)
    async def forward(self, interaction, button):
        last = (len(self.sections[self.section]) - 1) // _PAGE_SIZE
        self.page = min(last, self.page + 1)
        await self.update(interaction)


async def _reopen(interaction, section, page):
    client = interaction.client
    await show_guide(interaction, client.tree, client.guild_scope, client._command_ids, client.guide_staff,
                     section=section, page=page)


async def show_guide(interaction, tree, guild_scope, command_ids, staff, *, section=None, page=0):
    if interaction.guild_id != guild_scope.id:
        await interaction.response.send_message(message(interaction.locale, "access.wrong_guild"), ephemeral=True)
        return
    commands = [cmd for cmd in tree.walk_commands(guild=guild_scope) if isinstance(cmd, app_commands.Command)]
    office_commands = {prefix for prefix, members in staff.items() if interaction.user.id in members}
    if interaction.permissions.administrator:
        office_commands.update(("admin setup", "admin admission"))
    view = CommandGuide(commands, command_ids, interaction.locale, office_commands,
                        owner=(interaction.guild_id, interaction.user.id))
    if section in view.sections:
        view.section = section
        view.page = min(page, (len(view.sections[section]) - 1) // _PAGE_SIZE)
    await reply(interaction, embed=view.panel(interaction), view=view)
