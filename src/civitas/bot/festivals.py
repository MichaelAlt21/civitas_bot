"""Annual civic calendar and voluntary fireworks viewing through Discord."""

from datetime import datetime, time, timedelta
from functools import partial

import discord

from civitas.app.seasons import conditions

from .history import screen
from .controls import Actions, Field, Form
from .fireworks import fireworks, postcard
from .localization import command_description, message
from .portraits import can_attach
from .responses import send_private_lines as reply
from .weather import forecast, local_time


def _admin(click):
    return getattr(getattr(click, "permissions", None), "administrator", False) is True


def _name(loc, entry):
    return message(loc, "holiday."+entry.kind)


def _date(loc, entry, today):
    next_day = entry.next_date(today)
    if not next_day:
        return message(loc, "fest.unset")
    if next_day == today:
        return message(loc, "chronicle.now")
    return next_day.strftime("%d.%m.%Y")


def add_calendar(group, service, respond, projects):
    @group.command(name="calendar", description=command_description("city.calendar"))
    @screen
    async def calendar(interaction: discord.Interaction):
        async with respond(interaction):
            await overview(interaction)

    async def overview(click):
        loc = click.locale
        entries = await service.calendar(click.guild_id)
        now = local_time(click)
        today = now.date()
        entries = sorted(entries, key=lambda h: h.next_date(today) or datetime.max.date())
        view = Actions(click)

        async def select(choice, index):
            await open_holiday(choice, entries[index].kind)

        view.select("fest.choose", [(i, f"{_date(loc, e, today)} · {_name(loc, e)}") for i, e in enumerate(entries)],
                    select)
        if can_attach(click):
            view.button("fest.show", show, style=discord.ButtonStyle.primary)
        view.button("ui.projects", projects.callback)
        view.button("ui.refresh", calendar.callback)
        start = now.replace(hour=now.hour//6*6, minute=0, second=0, microsecond=0)
        lines = [f"**{message(loc, 'fest.city_time')} · {now:%d.%m.%Y · %H:%M}**", forecast(loc, conditions(now, entries))]
        for i in range(1, 4):
            at = start + timedelta(hours=6*i)
            lines.append(f"{at:%d.%m · %H:%M}  —  {forecast(loc, conditions(at, entries))}")
        lines.append("\n**"+message(loc, "fest.annual")+"**")
        lines.extend(f"{_date(loc, e, today)}  ·  {_name(loc, e)}" for e in entries)
        if _admin(click):
            lines.append(message(loc, "fest.edit_hint"))
        await reply(click, *lines, title=message(loc, "ui.calendar"), view=view)

    @screen
    async def open_holiday(click, kind):
        async with respond(click):
            await detail(click, kind)

    async def detail(click, kind):
        loc = click.locale
        entries = await service.calendar(click.guild_id)
        entry = next(e for e in entries if e.kind == kind)
        today = local_time(click).date()
        day = entry.next_date(today)
        title = _name(loc, entry)
        lines = [f"**{title}** · {_date(loc, entry, today)}", message(loc, "fest."+kind)]
        view = Actions(click)
        draw = None
        if day:
            scene = conditions(datetime.combine(day, time(21)), entries)
            lines.append(message(loc, "fest.preview")+" · "+forecast(loc, scene))
            draw = partial(postcard, scene, title, day)
        if can_attach(click):
            view.button("fest.show", show, style=discord.ButtonStyle.primary)
        view.button("ui.calendar", calendar.callback)
        if _admin(click):
            async def save(submission, value=None):
                async with respond(submission):
                    await service.set_holiday(submission.guild_id, submission.user.id, administrator=_admin(submission),
                                              kind=kind, revision=entry.revision, day=value)
                    await overview(submission)

            async def edit(choice):
                field = Field("fest.date", 5, default=entry.day.strftime("%d.%m") if entry.day else None,
                              placeholder="15.09")
                await choice.response.send_modal(Form(choice, title, (field,), save))

            view.button("fest.edit", edit)
            if entry.day:
                view.confirm("fest.disable", message(loc, "fest.confirm", name=title), save)
        await reply(click, *lines, title=title, view=view, draw=draw)

    @screen
    async def show(click):
        async with respond(click):
            view = Actions(click)
            view.button("ui.calendar", calendar.callback)
            await reply(click, message(click.locale, "fest.performance" if can_attach(click) else "fest.text"),
                        title=message(click.locale, "fest.show"), view=view, draw=fireworks)

    return calendar
