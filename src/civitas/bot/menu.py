"""Single, private entry point to the guild's enabled services."""

import asyncio
import logging
from functools import partial

import discord
from discord import app_commands

from civitas.app.agenda import Agenda, AgendaService

from .agenda import PAGE_SIZE, PANELS, QUEUES, ROUTES, describe, diagnostics, label
from .city_art import atlas
from .controls import Actions, confirm_action, show_prompt
from .panel import defer_reply, private_source
from .graphics import artwork, cards_enabled
from .history import bind, remember
from .guide import staff_scope
from .lighting import lighting
from .localization import language_for_locale, message
from .menu_forms import CommandForm, description
from .office_art import PALETTE, office_card
from .waterfront import stages
from .weather import forecast, scenery

_DISTRICTS = {
    "profile": "art.citizen", "wallet balance": "art.bank", "jobs list": "art.jobs",
    "market list": "art.trade", "election results": "art.vote", "court case list": "art.court",
}

# Each section has at most one action picker, plus shortcuts for frequent tasks.
SECTIONS = {
    "home": ("menu.home", "🏛️", tuple(_DISTRICTS)),
    "city": ("city.title", "🌆", ("city projects", "city towers", "city history", "city paper", "city chronicle",
                                 "city capsules")),
    "citizen": ("menu.hub", "🪪", ("profile", "citizen register", "help", "assets homes")),
    "wallet": ("guide.wallet", "💳", ("wallet balance", "wallet transfer", "wallet history")),
    "jobs": ("guide.jobs", "💼", ("jobs quick", "jobs careers", "jobs firms", "jobs list", "work list", "work mine")),
    "market": ("guide.market", "🏢", ("company info", "market list", "market order", "assets catalog", "assets mine", "assets resale")),
    "government": ("guide.government", "🏛️", ("government offices", "election results", "treasury report", "contracts list")),
    "case": ("menu.case", "⚖️", ("court case list", "court case civil", "court case decision")),
    "justice": ("menu.justice", "📜", ("court current", "prosecutor current", "court appeal show")),
    "laws": ("menu.laws", "📚", ("law list", "decree list")),
    "commission": ("menu.commission", "🗳️", ("election commission active", "election results")),
    "staff": ("menu.staff", "⚙️", ("jobs staff review", "admin admission list", "admin setup status")),
}
_CABINETS = {
    "president": ("decree register", "contracts create", "treasury budget", "city projects",
                  "contracts list", "treasury report"),
    "senator": ("law register", "treasury budget", "contracts list", "city projects", "law list", "decree list"),
}
_SHORT = {
    "treasury budget": "desk.budget", "contracts create": "desk.contract",
    "city projects": "ui.projects", "city paper": "ui.paper",
    "city towers": "ui.towers", "city history": "ui.history_lane",
    "city chronicle": "ui.chronicle",
    "city capsules": "ui.capsules",
    "assets resale": "ui.resale",
    "assets homes": "home.title",
    "profile": "ui.profile", "citizen register": "start.register_button", "help": "guide.title",
    "wallet balance": "ui.balance", "wallet history": "ui.history", "wallet transfer": "menu.transfer",
    "jobs quick": "dice.title", "jobs firms": "dice.firms",
    "jobs careers": "ui.careers", "jobs list": "ui.jobs", "work list": "ui.work", "work mine": "ui.work_mine", "company info": "menu.company",
    "market list": "ui.offers", "market order": "ui.orders", "assets catalog": "ui.catalog", "assets mine": "ui.owned",
    "government offices": "menu.offices", "election results": "ui.results", "treasury report": "menu.report",
    "contracts list": "ui.contracts", "court case list": "ui.cases", "court case civil": "ui.civil",
    "court case decision": "ui.decision", "court current": "menu.judge", "prosecutor current": "menu.prosecutor",
    "court appeal show": "ui.appeal", "law list": "ui.law", "decree list": "ui.decree",
    "jobs staff review": "ui.queue", "election commission active": "ui.active",
    "admin admission list": "menu.admission", "admin setup status": "menu.setup",
    "decree register": "desk.publish_decree", "court nominate": "desk.nominate_judge",
    "prosecutor nominate": "desk.nominate_prosecutor", "law register": "desk.publish_law",
    "law revision": "desk.check_law", "decree revision": "desk.check_decree",
    "court case schedule": "desk.schedule", "court case charge": "desk.charge",
    "jobs staff publish": "ui.publish",
}
_GROUPS = {
    "city": "city",
    "start": "citizen", "help": "citizen", "profile": "citizen", "citizen": "citizen", "wallet": "wallet",
    "jobs": "jobs", "work": "jobs", "market": "market", "company": "market", "assets": "market",
    "government": "government", "election": "government", "contracts": "government", "treasury": "government",
    "court": "justice", "prosecutor": "justice", "law": "laws", "decree": "laws",
}
_CONFIRM = {"citizen register", "election commission open_impeachment"}
_BROWSE = {
    "assets homes",
    "city towers", "city history", "assets catalog", "assets mine", "assets resale",
    "jobs list", "work list", "work mine", "market list", "market order", "company info",
    "court case list", "law list", "decree list", "contracts list",
}
_LOG = logging.getLogger(__name__)


def _section(name, interaction, staff):
    root = name.split()[0]
    if prefix := staff_scope(name):
        if prefix in {"admin admission", "admin setup"}:
            allowed = interaction.permissions.administrator
        else:
            allowed = interaction.user.id in staff.get(prefix, ())
        if allowed:
            return "commission" if prefix == "election commission" else "staff"
        return None
    if name.startswith("court case "):
        return "case"
    return _GROUPS.get(root)


def _options(locale, commands):
    return [
        discord.SelectOption(label=description(locale, command)[:100], value=name)
        for name, command in commands.items()
    ]


class MainMenu(Actions):
    def __init__(self, interaction, tree, scope, staff, service: AgendaService | None = None):
        super().__init__(interaction)
        self.tree, self.scope, self.service = tree, scope, service
        self.staff = staff
        self.section = "home"
        self.focus = None
        self.page = 0
        self.unavailable = False
        self._navigation = asyncio.Lock()
        self.display_name = discord.utils.escape_markdown(interaction.user.display_name)
        self.avatar = interaction.user.display_avatar.url
        self._populate(interaction, Agenda())

    def _populate(self, interaction, agenda):
        self.agenda = agenda
        self.mandates = {term.office: term for term in agenda.mandates if term.office in PALETTE}
        self.sections = dict(SECTIONS)
        self.commands = {}
        self.groups = {}
        for command in self.tree.walk_commands(guild=self.scope):
            if not isinstance(command, app_commands.Command):
                continue
            name = command.qualified_name
            if agenda.access_revoked and not name.startswith("admin "):
                continue
            section = _section(name, interaction, self.staff)
            if self.service and section == "commission" and "commission" not in agenda.offices:
                continue
            if self.service and name.startswith("jobs staff ") and "reviewer" not in agenda.offices:
                continue
            if section:
                self.commands[name] = command
                self.groups.setdefault(section, {})[name] = command
        for role in agenda.offices:
            if role not in PANELS:
                continue
            icon, names = PANELS[role]
            commands = {name: self.commands[name] for name in names if name in self.commands}
            if commands:
                self.groups[role] = commands
                shortcuts = tuple(name for name in _CABINETS.get(role, commands) if name in commands and name in _SHORT)
                self.sections[role] = (f"desk.{role}", icon, shortcuts[:6 if role in _CABINETS else 3])
        self.notices = tuple(n for n in agenda.items if ROUTES[n.kind][0] in self.commands)
        if agenda.registered:
            self.sections["inbox"] = ("desk.inbox", "🔔", ())
        if agenda.diagnostics:
            self.sections["diagnostics"] = ("desk.diagnostics", "🛠️", ())
        self.sections = {key: value for key, value in self.sections.items()
                         if key in self.groups or key in ("home", "inbox", "diagnostics")}
        self.home_labels = {
            i: message(self.locale, key) for i, (name, key) in enumerate(_DISTRICTS.items())
            if name in self.commands
        }

    def _queued(self, focus):
        if not focus:
            return self.notices
        return tuple(n for n in self.notices if n.kind in QUEUES[focus])

    async def reload(self, interaction, section, page=0, focus=None):
        self.unavailable = False
        if self.service:
            try:
                data = await asyncio.wait_for(self.service.load(interaction.guild_id, interaction.user.id), timeout=5)
            except Exception as error:
                _LOG.warning("Personal menu unavailable (%s)", type(error).__name__)
                data = Agenda()
                self.unavailable = True
            self._populate(interaction, data)
        self.section = section if section in self.sections else "home"
        self.focus = focus if self.section == "inbox" and focus in QUEUES and focus in self.sections else None
        entries = self.agenda.diagnostics.pending if self.section == "diagnostics" else self._queued(self.focus)
        self.page = max(0, min(page, (len(entries) - 1) // PAGE_SIZE))

    async def _navigate(self, click, *, section, page=0, focus=None):
        if not await self.interaction_check(click):
            return
        await click.response.defer()
        # Keep the rendered attachment, menu controls and active section together.
        async with self._navigation:
            await self.reload(click, section, page, focus)
            await self.update_message(click)

    def panel(self, interaction):
        embed = self.render()
        remember(interaction, _reopen, self.section, self.page, self.focus)
        row = 1 if sum(item.row == 1 for item in self.children) < 5 else 3
        bind(interaction, self, row=row, home=self.section == "home")
        return embed

    async def update_message(self, interaction):
        payload = await self.presentation(interaction, self.panel(interaction))
        file = payload.pop("file", None)
        await interaction.edit_original_response(view=self, attachments=[file] if file else [],
                                                 allowed_mentions=discord.AllowedMentions.none(), **payload)

    def _inbox(self, embed):
        start = self.page * PAGE_SIZE
        focus = self.focus
        notices = self._queued(focus)
        items = notices[start:start + PAGE_SIZE]
        if focus:
            embed.title = message(self.locale, "queue." + focus)
            self.button("desk.inbox", partial(self._navigate, section="inbox"), row=3)
        else:
            for key in QUEUES:
                if key in self.sections and self._queued(key):
                    self.button("queue." + key, partial(self._navigate, section="inbox", focus=key), row=3)
        embed.description = describe(self.locale, items)
        pages = max(1, (len(notices) + PAGE_SIZE - 1) // PAGE_SIZE)
        embed.title += f"  ·  {self.page + 1}/{pages}"
        if not items:
            return
        picker = discord.ui.Select(row=2, placeholder=message(self.locale, "desk.open"), options=[
            discord.SelectOption(label=label(self.locale, item), value=f"{item.kind}/{item.reference}")
            for item in items
        ])
        by_key = {f"{item.kind}/{item.reference}": item for item in items}
        page = self.page

        async def open_item(click):
            item = by_key.get(picker.values[0])
            if not item or not await self.interaction_check(click):
                return
            name, argument = ROUTES[item.kind]
            if name not in self.commands or not _section(name, click, self.staff):
                await show_prompt(click, message(click.locale, "menu.expired"))
                return
            click.extras["agenda_page"] = page
            click.extras["agenda_focus"] = focus
            command = self.commands[name]
            values = {argument: item.reference}
            if item.kind.startswith("replace_"):
                async def nominate(request, **kwargs):
                    request.extras.update(agenda_page=page, agenda_focus=focus)
                    await command.callback(request, **kwargs)
                await click.response.send_modal(CommandForm(click, command, nominate, bound=values))
                return
            if item.kind.startswith("sign_"):
                role = item.kind.removeprefix("sign_").upper()
                values["role"] = app_commands.Choice(name=role, value=role)
            await command.callback(click, **values)

        picker.callback = open_item
        self.add_item(picker)
        if page:
            self.button("guide.previous", partial(self._navigate, section="inbox", page=page - 1, focus=focus))
        if page + 1 < pages:
            self.button("guide.next", partial(self._navigate, section="inbox", page=page + 1, focus=focus))

    async def _launch(self, interaction, *, name, shortcut=False):
        origin, page = self.section, self.page
        command = self.commands.get(name)
        if not command or not _section(name, interaction, self.staff):
            await show_prompt(interaction, message(interaction.locale, "menu.expired"))
            return

        async def run(click, **values):
            if not _section(name, click, self.staff) or not await self.interaction_check(click):
                await show_prompt(click, message(click.locale, "menu.expired"))
                return
            if origin != "home" and self.service:
                click.extras["menu_section"] = origin
                if origin == "inbox":
                    click.extras["agenda_page"] = page
            if origin == "arbiter" and name == "market order" and shortcut:
                values["disputes_only"] = True
            await command.callback(click, **values)

        if name in _CONFIRM:
            prompt = f"**{message(interaction.locale, 'menu.review')}**\n{description(interaction.locale, command)}"
            await confirm_action(interaction, prompt, run)
        elif command.parameters and (any(p.required for p in command.parameters)
                                     or not (shortcut or name in _BROWSE)):
            bound = {"correction_case_id": None} if shortcut and name in ("law register", "decree register") else {}
            await interaction.response.send_modal(CommandForm(interaction, command, run, bound=bound))
        else:
            await run(interaction)

    async def presentation(self, interaction, embed):
        enabled = cards_enabled(interaction)
        draw = None
        if self.section == "home" and not self.unavailable and not self.agenda.access_revoked:
            scene = await scenery(interaction)
            embed.description = (embed.description or "") + "\n\n" + forecast(self.locale, scene)
            draw = partial(atlas, tuple(self.home_labels.items()), phase=lighting(interaction), scene=scene)
        districts = self.agenda.districts
        if self.section == "home":
            if districts.sponsors:
                names = " · ".join(discord.utils.escape_mentions(discord.utils.escape_markdown(name, ignore_links=False))
                                   for name in districts.sponsors)
                embed.description += "\n" + message(self.locale, "district.ad") + " · " + names[:450]
            if districts.hosts:
                embed.description += "\n" + message(self.locale, "district.party") + " · " + " ".join(
                    f"<@{host}>" for host in districts.hosts)
        if draw and (self.agenda.sites or districts.towers or districts.monuments):
            state = stages(self.agenda.sites) if self.agenda.sites else ()
            draw = partial(draw, state, language_for_locale(self.locale), districts)
        term = self.mandates.get(self.section)
        if term:
            draw = partial(office_card, language_for_locale(self.locale), term)
        files = await artwork(interaction, embed, draw) if enabled else {}
        if files and self.section == "home":
            embed.description += "\n\n" + message(self.locale, "menu.map_hint")
            files["file"].description = " · ".join(
                f"{i + 1:02d} {title}" for i, title in self.home_labels.items()
            )
        if self.section == "home" and self.agenda.sites:
            status = " · ".join(message(self.locale, "city."+s.project.value) + " — " +
                                message(self.locale, "city."+s.status.value.lower()) for s in self.agenda.sites)
            if files:
                files["file"].description += " · " + status
            else:
                embed.description += "\n\n" + status
        if self.section == "home" and (districts.towers or districts.monuments):
            summary = message(self.locale, "district.skyline", n=str(len(districts.towers)), m=str(districts.monuments))
            if files:
                files["file"].description += " · " + summary
            else:
                embed.description += "\n\n" + summary
        if term and not files:
            embed.description += "\n" + message(
                self.locale, "office.progress", start=discord.utils.format_dt(term.starts_at, "d"),
                percent=term.elapsed_percent,
            )
        if not enabled:
            return {"embed": None, "content": f"**{embed.title}**\n{embed.description}\n{embed.footer.text}"}
        return {"content": None, "embed": embed, **files}

    def render(self):
        self.clear_items()
        loc = self.locale
        key, icon, shortcuts = self.sections[self.section]
        title = message(loc, "menu.title" if self.section == "home" else key)
        embed = discord.Embed(title=f"{icon}  {title}", colour=0xD9B66F,
                              description=message(loc, "menu.intro" if self.section == "home" else "menu.hint"))
        embed.set_author(name=f"CIVITAS   /   {self.display_name}", icon_url=self.avatar)
        embed.set_footer(text=message(loc, "menu.footer"))
        if term := self.mandates.get(self.section):
            embed.colour = discord.Colour.from_str(PALETTE[self.section][-1])
            embed.description = message(
                loc, "office.until", date=discord.utils.format_dt(term.ends_at, "f"),
                relative=discord.utils.format_dt(term.ends_at, "R"),
            )
        if self.section in _CABINETS:
            relevant = self._queued(self.section)
            embed.description += f"\n\n**{message(loc, 'desk.inbox')} · {len(relevant)}**\n{describe(loc, relevant[:3])}"
        if self.section in ("home", "government"):
            for office, url in self.agenda.poll_links[:2]:
                label = message(loc, f"government.office.{office.value.lower()}")
                self.add_item(discord.ui.Button(label=f"{message(loc, 'campaign.vote')} · {label}", url=url, row=4))
        sections = discord.ui.Select(row=0, placeholder=message(loc, "guide.choose"), options=[
            discord.SelectOption(label=message(loc, label), value=name, emoji=emoji, default=self.section == name)
            for name, (label, emoji, _) in self.sections.items()
        ])

        async def switch(click):
            selected = sections.values[0]
            if selected in self.sections:
                await self._navigate(click, section=selected)

        sections.callback = switch
        self.add_item(sections)
        if self.section != "home":
            self.button("ui.home", partial(self._navigate, section="home"))
        if self.service:
            self.button("ui.refresh", partial(self._navigate, section=self.section, page=self.page, focus=self.focus))
        if self.section == "home" and self.agenda.access_revoked:
            embed.description = message(loc, "access.not_allowed")
            return embed
        if self.section == "inbox":
            self._inbox(embed)
            if "wallet receipts" in self.commands:
                self.button("desk.receipts", partial(self._launch, name="wallet receipts"), row=4)
            return embed
        if self.section == "diagnostics":
            report = self.agenda.diagnostics
            embed.description = diagnostics(loc, report)
            if report.pending:
                start = self.page * PAGE_SIZE
                pages = (len(report.pending) + PAGE_SIZE - 1) // PAGE_SIZE
                embed.description += (
                    f"\n\n**{message(loc, 'desk.waiting')} · {self.page + 1}/{pages}**\n"
                    + describe(loc, report.pending[start:start + PAGE_SIZE])
                )
                for step, key in ((-1, "guide.previous"), (1, "guide.next")):
                    if 0 <= self.page + step < pages:
                        self.button(key, partial(self._navigate, section="diagnostics", page=self.page + step), row=3)
            for name, key in (("admin cases", "desk.cases"), ("admin audit", "desk.audit"),
                              ("admin maintenance", "desk.maintenance"), ("jobs careers", "ui.careers"),
                              ("admin exchange", "dice.admin")):
                if name in self.commands:
                    self.button(key, partial(self._launch, name=name, shortcut=True), row=2)
            return embed
        if self.agenda.registered:
            count = len(self.notices)
            self.button("desk.inbox", partial(self._navigate, section="inbox"), style=discord.ButtonStyle.primary)
            focus = "case" if self.section in ("judge", "prosecutor") else self.section
            if focus in QUEUES:
                self.button("queue." + focus, partial(self._navigate, section="inbox", focus=focus))
            if self.section in _CABINETS and "court case returns" in self.commands:
                kind = "DECREE" if self.section == "president" else "LAW"
                self.button("queue.returns", partial(self.commands["court case returns"].callback,
                                                    act_kind=app_commands.Choice(name=kind, value=kind)))
            if self.section == "home":
                embed.description = f"**{message(loc, 'desk.inbox')}  ·  {count}**\n{describe(loc, self.notices[:3])}"
                for office, closes in self.agenda.voting:
                    text = message(loc, f"desk.vote.{office.value.lower()}", date=discord.utils.format_dt(closes, "f"))
                    embed.description += f"\n\n🗳️  {text}"
                roles = [message(loc, self.sections[r][0]) for r in self.agenda.offices if r in self.sections]
                if roles:
                    embed.description += f"\n\n**{message(loc, 'desk.roles')}**\n" + "  ·  ".join(roles)
        elif self.unavailable:
            embed.description += "\n\n" + message(loc, "desk.error")
        if self.section == "home":
            actions = {name: self.commands[name] for name in
                       ("citizen register", "profile", "wallet transfer", "work mine", "government offices",
                        "treasury report", "law list", "city towers", "city history", "city chronicle",
                        "city calendar", "help") if name in self.commands}
            if not self.agenda.registered:
                self.button("start.register_button", partial(self._launch, name="citizen register"),
                            style=discord.ButtonStyle.success)
            else:
                actions.pop("citizen register", None)
                for name in ("city projects", "city paper"):
                    if name in self.commands:
                        self.button(_SHORT[name], partial(self._launch, name=name))
            self.button("guide.title", partial(self._launch, name="help"))
        else:
            actions = self.groups[self.section]

        picker = discord.ui.Select(row=2, placeholder=message(loc, "menu.action"), options=_options(loc, actions))

        async def choose(click):
            if picker.values[0] in actions:
                await self._launch(click, name=picker.values[0])

        picker.callback = choose
        self.add_item(picker)
        for i, name in enumerate(shortcuts):
            if name not in self.commands:
                continue
            label = message(loc, _SHORT[name])
            if self.section == "arbiter" and name == "market order":
                label = message(loc, "ui.dispute_queue")
            if self.section == "home":
                label = f"{i + 1:02d}  {self.home_labels[i]}"
            button = discord.ui.Button(label=label, row=3 + i // 3,
                                       style=discord.ButtonStyle.primary)
            button.callback = partial(self._launch, name=name, shortcut=True)
            self.add_item(button)
        return embed


async def _reopen(click, section, page, focus):
    client = click.client
    await show_menu(click, client.tree, client.guild_scope, client.guide_staff, client.agenda_service,
                    section=section, page=page, focus=focus)


async def show_menu(interaction, tree, scope, staff, service=None, *, section="home", page=0, focus=None):
    if interaction.guild_id != scope.id:
        await interaction.response.send_message(message(interaction.locale, "access.wrong_guild"), ephemeral=True)
        return
    view = MainMenu(interaction, tree, scope, staff, service)
    if service or private_source(interaction):
        await defer_reply(interaction)
        await view.reload(interaction, section, page, focus)
        await view.update_message(interaction)
        return
    payload = await view.presentation(interaction, view.panel(interaction))
    await interaction.response.send_message(
        view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none(), **payload,
    )
