"""Private vacancy board, employment confirmations and operator tools."""

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import replace
from functools import partial

import discord
from discord import app_commands

from civitas.app.career_library import PROFESSIONS, match
from civitas.app.careers import CareerError, CareerService, Terms, allocation, weekly_cost
from civitas.app.jobs import JobError
from civitas.domain.ledger import LedgerError

from .history import screen
from .controls import Actions, Field, Form
from .panel import defer_reply
from .job_art import profession, vacancies
from .localization import command_description, language_for_locale, message
from .responses import send_private_lines as reply

PAGE_SIZE = 6
log = logging.getLogger(__name__)


def _terms(ru, en, slots, daily, costs):
    fields = [slots, daily, *(part.strip() for part in costs.split("/"))]
    if len(fields) != 4 or any(not (v.isascii() and v.isdecimal()) for v in fields):
        raise CareerError("invalid")
    return Terms(ru, en, *map(int, fields))


def add_careers(jobs: app_commands.Group, service: CareerService, symbol: str):
    @asynccontextmanager
    async def respond(click):
        await defer_reply(click)
        try:
            yield
            return
        except CareerError as error:
            key = "career." + str(error)
        except JobError as error:
            key = "jobs.error." + error.reason.value
        except LedgerError as error:
            reason = error.reason.value
            key = ("wallet.error." + reason if reason in {"in_custody", "insufficient_funds", "economy_read_only"}
                   else "error.temporary")
        view = Actions(click)
        view.button("ui.careers", board.callback)
        if service.manager(click.guild_id, click.user.id):
            view.button("career.admin", partial(show, admin=True))
        await reply(click, message(click.locale, key), view=view)

    def edit_button(view, catalog, position=None):
        key = "career.edit" if position else "career.new"
        t = position.terms if position else Terms("", "", 1, 2)

        async def save(click, *values):
            async with respond(click):
                await service.edit(click.guild_id, click.user.id, catalog.revision,
                                   position.id if position else None, _terms(*values))
                await render(click, admin=True)

        async def open_form(click):
            fields = (
                Field("career.ru", 48, default=t.name_ru or None),
                Field("career.en", 48, default=t.name_en or None),
                Field("career.slots", 3, default=str(t.slots)),
                Field("career.rate", 7, default=str(t.daily)),
                Field("career.costs", 18, default=f"{t.training} / {t.gear}"),
            )
            await click.response.send_modal(Form(click, message(click.locale, key), fields, save))

        view.button(key, open_form, style=discord.ButtonStyle.primary)

    @screen
    async def presets(click, index=None, *, release=None, page=1):
        async with respond(click):
            loc = click.locale
            catalog = await service.catalog(click.guild_id, click.user.id, admin=True)
            ru = language_for_locale(loc) == "ru"
            view = Actions(click)
            view.button("career.admin", partial(show, admin=True))
            if index is None:
                options = []
                for i, entry in enumerate(PROFESSIONS):
                    t = entry.terms
                    if any(p.terms.name_ru.casefold() == t.name_ru.casefold() or
                           p.terms.name_en.casefold() == t.name_en.casefold() for p in catalog.positions):
                        continue
                    options.append((i, f"{t.name_ru if ru else t.name_en} · {7*t.daily} {symbol}"))
                view.select("career.presets", options, presets)
                await reply(click, message(loc, "career.library" if options else "career.used"), view=view)
                return

            entry = PROFESSIONS[index]
            terms = replace(entry.terms, slots=1)
            name = terms.name_ru if ru else terms.name_en
            total, _ = allocation(catalog, terms, release)
            lines = [f"**{name}**", entry.idea_ru if ru else entry.idea_en,
                     message(loc, "career.summary", free="1", slots="1", rate=str(terms.daily),
                             fee=str(terms.training+terms.gear), unit=symbol),
                     message(loc, "career.fee", training=str(terms.training), gear=str(terms.gear), unit=symbol),
                     message(loc, "career.plan", old=str(weekly_cost(catalog.positions)), cost=str(total),
                             cap=str(catalog.cap), unit=symbol)]
            view.button("career.presets", presets)
            if release is not None:
                source = discord.utils.escape_markdown(profession(loc, catalog.find(release)))
                lines.append(message(loc, "career.replace", name=source))
            if total <= catalog.cap:
                async def confirm(choice):
                    async with respond(choice):
                        await service.allocate(choice.guild_id, choice.user.id, catalog.revision, terms, release)
                        await render(choice, admin=True, notice=message(choice.locale, "career.opened", name=name))

                view.confirm("career.activate", "\n".join(lines), confirm)
            else:
                options = [p for p in catalog.positions
                           if p.free and allocation(catalog, terms, p.id)[0] <= catalog.cap]
                lines.append(message(loc, "career.transfer" if options else "career.no_source"))
                sources = options[(page-1)*25:page*25]

                async def transfer(selection, number):
                    await presets(selection, index, release=number)

                view.select("career.release", [(p.id, profession(loc, p)) for p in sources], transfer)
                view.pages(partial(presets, index=index), page, len(options) > page*25)
            await reply(click, *lines, view=view)

    @screen
    async def show(click, number=None, *, admin=False, page=1, mode="all"):
        async with respond(click):
            await render(click, number, admin=admin, page=page, mode=mode)

    async def render(click, number=None, *, admin=False, page=1, mode="all", notice=None):
        loc = click.locale
        manager = service.manager(click.guild_id, click.user.id)
        try:
            catalog = await service.catalog(click.guild_id, click.user.id, admin=admin)
        except CareerError as error:
            if admin or not manager or str(error) != "denied":
                raise
            return await render(click, admin=True)

        def label(key, **fields):
            return message(loc, "career." + key, unit=symbol, **fields)

        def summary(p):
            if not p.terms.slots:
                return label("closed")
            return label("summary", free=str(p.free), slots=str(p.terms.slots),
                         rate=str(p.terms.daily), fee=str(p.price))

        view = Actions(click)
        title = label("admin") if admin else message(loc, "ui.careers")
        current = catalog.current
        header = [label("fund", cost=str(weekly_cost(catalog.positions)), cap=str(catalog.cap))
                  if admin else label("rules")]
        if notice:
            header.insert(0, notice)
        if current:
            name = discord.utils.escape_markdown(profession(loc, catalog.find(current.career_id)))
            header.append(label("current", name=name, rate=str(current.daily),
                                due=discord.utils.format_dt(current.due, "R")))

            async def quit_job(confirm):
                async with respond(confirm):
                    await service.quit(confirm.guild_id, confirm.user.id, current.id)
                    await render(confirm, notice=message(confirm.locale, "career.resigned"))

            if number is None or number == current.career_id:
                view.confirm("career.quit", label("quit_prompt", name=name), quit_job)
            else:
                view.button("career.my_job", partial(show, number=current.career_id))

        if number is not None:
            p = catalog.find(number)
            t = p.terms
            name = discord.utils.escape_markdown(profession(loc, p))
            if current and current.career_id == p.id:
                if entry := match(t):
                    idea = entry.idea_ru if language_for_locale(loc) == "ru" else entry.idea_en
                    header.append(label("idea", idea=idea))
                view.button("ui.careers", partial(show, page=page, mode=mode))
                await reply(click, *header, title=label("my_job"), view=view)
                return
            lines = [f"**{name}** · {summary(p)}",
                     label("paid") if p.qualified else label("fee", training=str(t.training), gear=str(t.gear))]
            if p.price:
                lines.append(label("recover", n=str((p.price+t.daily-1)//t.daily)))
            if entry := match(t):
                idea = entry.idea_ru if language_for_locale(loc) == "ru" else entry.idea_en
                lines.append(label("idea", idea=idea))
            if admin:
                lines.append(label("occupied_count", n=str(p.occupied)))
                edit_button(view, catalog, p)
                if t.slots:
                    async def close(confirm):
                        async with respond(confirm):
                            await service.edit(confirm.guild_id, confirm.user.id, catalog.revision,
                                               p.id, replace(t, slots=0))
                            await render(confirm, admin=True, page=page)

                    view.confirm("career.stop", label("close_prompt", name=name), close)
            elif not current and p.free:
                async def hire(confirm):
                    async with respond(confirm):
                        await service.hire(confirm.guild_id, confirm.user.id, p, catalog.revision, str(confirm.id))
                        await render(confirm, notice=message(confirm.locale, "career.hired"))

                prompt = label("prompt" if p.price else "free_prompt", name=name, rate=str(t.daily), fee=str(p.price))
                view.confirm("career.hire", prompt, hire)
            elif not p.free:
                lines.append(label("full"))
            elif current:
                lines.append(label("switch"))
            view.button("career.admin" if admin else "ui.careers", partial(show, admin=admin, page=page, mode=mode))
            await reply(click, *lines, *header, title=title, view=view)
            return

        positions = [p for p in catalog.positions if admin or p.terms.slots]
        if not admin:
            positions.sort(key=lambda p: not p.free)
            if mode != "all":
                positions = [p for p in positions if p.free and (mode == "available" or not p.price)]
                header.append(message(loc, "career."+mode))
            for key in ("available", "free_entry", "all"):
                if key != mode:
                    view.button("career."+key, partial(show, mode=key), row=3)
            if current:
                view.button("career.my_job", partial(show, number=current.career_id), row=3)
        page = min(page, max(1, (len(positions)+PAGE_SIZE-1)//PAGE_SIZE))
        rows = tuple(positions[(page-1)*PAGE_SIZE:page*PAGE_SIZE])
        view.select("career.select", ((p.id, profession(loc, p)) for p in rows),
                    partial(show, admin=admin, page=page, mode=mode), descriptions={p.id: summary(p) for p in rows})
        view.pages(partial(show, admin=admin, mode=mode), page, page*PAGE_SIZE < len(positions))
        if admin:
            edit_button(view, catalog)
            view.button("career.presets", presets)
            view.button("ui.careers", board.callback)
        else:
            if manager:
                view.button("career.admin", partial(show, admin=True))
            if tasks := jobs.get_command("list"):
                view.button("ui.jobs", tasks.callback)
        lines = [f"**{discord.utils.escape_markdown(profession(loc, p))}** · {summary(p)}" for p in rows]
        if not lines:
            lines.append(label("empty" if mode == "all" else "filtered_empty"))
        await reply(click, *header, *lines, title=title, view=view, color=0x53BBA2,
                    draw=partial(vacancies, loc, rows, symbol, page) if rows else None,
                    image_hint="\n".join(header) if rows else None)

    @jobs.command(name="careers", description=command_description("jobs.careers"))
    async def board(interaction: discord.Interaction):
        await show(interaction)


@asynccontextmanager
async def run_payroll(client, service):
    if service is None:
        yield
        return

    async def pay():
        await client.wait_until_ready()
        while not client.is_closed():
            try:
                await service.tick()
            except Exception as error:
                log.warning("Payroll delayed (%s)", type(error).__name__)
            await asyncio.sleep(60)

    task = asyncio.create_task(pay())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
