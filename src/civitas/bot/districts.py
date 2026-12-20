"""Discord navigation for company towers and voluntary citizen honours."""

from dataclasses import replace
from functools import partial

import discord
from discord import app_commands

from civitas.app.districts import DistrictError, Facade
from civitas.app.rewards import IMPORTS

from .history import screen
from .controls import Actions, Field, Form
from .district_art import gallery
from .lighting import lighting
from .weather import scenery
from .localization import command_description, message
from .portraits import portraits
from .responses import send_private_lines as reply

PAGE = 3
PRIMARY = discord.ButtonStyle.primary


def _safe(value):
    return discord.utils.escape_markdown(discord.utils.escape_mentions(value))


def _page(rows, page):
    page = max(1, min(page, (len(rows)+PAGE-1)//PAGE))
    return rows[(page-1)*PAGE:page*PAGE], page, page*PAGE < len(rows)


def add_district_commands(group, service, respond, projects, companies):
    @group.command(name="towers", description=command_description("city.towers"))
    @app_commands.describe(company_id=command_description("company.id"))
    async def towers(interaction: discord.Interaction, company_id: app_commands.Range[int, 1] | None = None):
        await business(interaction, company_id)

    @screen
    async def business(click, number=None, *, page=1):
        async with respond(click):
            loc = click.locale
            all_towers = await service.districts.towers(click.guild_id, click.user.id)
            view = Actions(click)
            if number is not None:
                tower = next((t for t in all_towers if t.id == number), None)
                if not tower:
                    raise DistrictError("missing")
                lines = [f"**{_safe(tower.name)}** · {message(loc, 'district.level'+str(tower.level))}",
                         _safe(tower.activity), message(loc, "district."+tower.facade.value)]
                for code in tower.decor:
                    if code == "badge":
                        lines.append("⭐ " + message(loc, "district.badge"))
                    elif code in IMPORTS:
                        lines.append("✦ " + getattr(IMPORTS[code], "ru" if loc == discord.Locale.russian else "en"))
                if tower.remaining is not None:
                    lines.append(message(loc, "district.left", n=str(tower.remaining)) if tower.remaining
                                 else message(loc, "district.max"))
                    view.button("district.design", partial(design, tower=tower), style=PRIMARY)
                if companies and (info := companies.get_command("info")):
                    view.button("district.company", partial(info.callback, company_id=number))
                view.button("ui.towers", partial(business, page=page))
                await reply(click, *lines, view=view, draw=partial(gallery, loc, (tower,), page,
                            phase=lighting(click), scene=await scenery(click)))
                return

            rows, page, more = _page(all_towers, page)
            view.select("district.firm", ((t.id, t.name) for t in rows), partial(business, page=page),
                        descriptions={t.id: message(loc, "district.level"+str(t.level)) for t in rows})
            view.pages(business, page, more)
            view.button("ui.history_lane", history.callback)
            view.button("ui.projects", projects.callback)
            hint = message(loc, "district.towers" if rows else "district.none")
            await reply(click, hint, *(f"**{_safe(t.name)}** · {message(loc,'district.level'+str(t.level))}"
                                        for t in rows), title=message(loc, "ui.towers"), view=view,
                        draw=partial(gallery, loc, rows, page, phase=lighting(click), scene=await scenery(click)) if rows else None,
                        image_hint=hint if rows else None)

    async def design(click, *, tower):
        async with respond(click):
            loc = click.locale
            view = Actions(click)
            choices = tuple(replace(tower, facade=f, name=message(loc, "district."+f.value)) for f in Facade)

            async def select(choice, index):
                async with respond(choice):
                    selected = choices[index]
                    await service.districts.design(choice.guild_id, choice.user.id, tower, selected.facade,
                                                   str(choice.id))
                    done = Actions(choice)
                    done.button("ui.towers", towers.callback)
                    done.button("district.office", partial(business, number=tower.id))
                    updated = replace(tower, facade=selected.facade)
                    await reply(choice, f"**{_safe(tower.name)}** · {selected.name}", view=done,
                                draw=partial(gallery, choice.locale, (updated,), 1,
                                             phase=lighting(choice), scene=await scenery(choice)))

            view.select("district.style", enumerate(item.name for item in choices), select)
            await reply(click, message(loc, "district.preview", name=_safe(tower.name)),
                        view=view, draw=partial(gallery, loc, choices, 1, phase=lighting(click), scene=await scenery(click)))

    @group.command(name="history", description=command_description("city.history"))
    @app_commands.describe(monument_id=command_description("city.monument_id"))
    async def history(interaction: discord.Interaction, monument_id: app_commands.Range[int, 1] | None = None):
        if monument_id is not None:
            await plaque(interaction, monument_id)
        else:
            await lane(interaction)

    @screen
    async def lane(click, *, page=1, pending=False):
        async with respond(click):
            loc = click.locale
            entries = await service.districts.gallery(click.guild_id, click.user.id, pending=pending)
            rows, page, more = _page(entries, page)
            people = await portraits(click, [item.subject for item in rows], photos=not pending)
            view = Actions(click)
            view.select("district.choose", ((m.id, f"№ {m.id} · {m.title}") for m in rows),
                        partial(plaque, page=page),
                        descriptions={m.id: people[m.subject].name if m.subject in people
                                      else message(loc, "district."+m.stage) for m in rows})
            view.pages(partial(lane, pending=pending), page, more)
            view.button("district.nominate", nominate, style=PRIMARY)
            if pending:
                view.button("ui.history_lane", history.callback)
            else:
                view.button("district.pending", partial(lane, pending=True))
            view.button("ui.towers", towers.callback)
            key = ("pending" if rows else "none_pending") if pending else ("honours" if rows else "empty")
            lines = []
            for item in rows:
                state = " · " + message(loc, "district."+item.stage) if pending else ""
                lines.append(f"№ {item.id} · <@{item.subject}> · **{_safe(item.title)}**{state}")
            await reply(click, message(loc, "district."+key), *lines, title=message(loc, "ui.history_lane"),
                        view=view, draw=partial(gallery, loc, rows, page, people, phase=lighting(click), scene=await scenery(click))
                        if rows and not pending else None)

    async def nominate(click):
        async with respond(click):
            loc = click.locale
            view = Actions(click)
            picker = discord.ui.UserSelect(placeholder=message(loc, "district.who"), row=0)

            async def choose(selection):
                subject = picker.values[0].id

                async def submit(submission, title, inscription):
                    async with respond(submission):
                        number = await service.districts.nominate(
                            submission.guild_id, submission.user.id, subject, title, inscription, str(submission.id))
                        await display(submission, number, 1)

                fields = (Field("district.title", 48), Field("district.inscription", 280))
                await selection.response.send_modal(Form(selection, message(loc, "district.nominate"), fields, submit))

            picker.callback = choose
            view.add_item(picker)
            await reply(click, message(loc, "district.rules"), view=view)

    @screen
    async def plaque(click, number, *, page=1):
        async with respond(click):
            await display(click, number, page)

    async def display(click, number, page):
        loc = click.locale
        item, actions = await service.districts.plaque(click.guild_id, click.user.id, number)
        view = Actions(click)
        lines = [f"**{_safe(item.title)}** · <@{item.subject}>", _safe(item.inscription),
                 message(loc, "district.author", name=f"<@{item.proposer}>"), message(loc, "district."+item.stage)]
        draw = None
        if item.opened:
            lines.append(discord.utils.format_dt(item.opened, "D"))
            people = await portraits(click, (item.subject,))
            draw = partial(gallery, loc, (item,), page, people, phase=lighting(click), scene=await scenery(click))

        async def decide(confirm, *, action):
            async with respond(confirm):
                await service.districts.decide(confirm.guild_id, confirm.user.id, number, action, item.stage)
                if action in ("approve", "consent"):
                    await display(confirm, number, 1)
                else:
                    back = Actions(confirm)
                    back.button("ui.history_lane", history.callback)
                    await reply(confirm, message(confirm.locale, "district.closed"), view=back)

        for action in actions:
            prompt = action if action in ("consent", "approve") else "close"
            view.confirm("district."+action, "\n".join(lines[:2] + [message(loc, "district.ask."+prompt)]),
                         partial(decide, action=action))
        if not item.opened:
            view.button("district.pending", partial(lane, pending=True, page=page))
        view.button("ui.history_lane", partial(lane, page=page if item.opened else 1))
        await reply(click, *lines, view=view, draw=draw)

    return towers, history
