"""Private city album with a term picker, two dated panoramas and an event log."""

from datetime import UTC
from functools import partial
from io import BytesIO

import discord
from PIL import Image

from civitas.app.seasons import Conditions

from .archive_art import gallery_card, term_status
from .city_art import GOLD, INK, MINT
from .history import screen
from .controls import Actions
from .district_art import skyline
from .graphics import WIDTH, _Print
from .illustration import PAPER
from .lighting import PHASES, lighting
from .localization import command_description, language_for_locale, message
from .portraits import portraits
from .responses import send_private_lines as reply
from .waterfront import DISTRICTS, district_stages, waterfront
from .weather import forecast, scenery

EVENTS_PER_PAGE = 8


def _date(at):
    return at.astimezone(UTC).strftime("%d.%m.%Y")


def _label(loc, archive, initial):
    if initial:
        return message(loc, "chronicle.start")
    if archive.term and archive.as_of >= archive.term.end:
        return message(loc, "chronicle.finish")
    return message(loc, "chronicle.now")


def _summary(loc, archive):
    def value(snapshot):
        return (sum(stage == "PAID" for _, stage in snapshot.sites),
                len(snapshot.districts.towers), snapshot.districts.monuments)

    labels = ("chronicle.open", "chronicle.towers", "chronicle.monuments")
    start = value(archive.start) if archive.start else None
    for i, current in enumerate(value(archive.finish)):
        yield message(loc, labels[i]), f"{start[i]} → {current}" if start else str(current)


def album(locale, archive, initial, name, phase="evening", scene=Conditions()):
    """Do not cache the president's display name or personal identifiers."""
    frame = archive.start if initial else archive.finish
    at = archive.term.start if initial else archive.as_of
    sheet = _Print(Image.new("RGB", (WIDTH, 1282), INK))
    sheet.text(40, 34, message(locale, "ui.chronicle").upper(), 21, GOLD, style="bold")
    sheet.text(1040, 34, _label(locale, archive, initial).upper(), 21, MINT, style="bold", anchor="rm")
    sheet.text(40, 84, name, 46, PAPER, style="serif", width=734, minimum=30)
    sheet.text(1040, 84, _date(at), 32, PAPER, style="mono", anchor="rm")
    for i, (title, total) in enumerate(_summary(locale, archive)):
        sheet.text(180+i*360, 141, f"{title}  {total}", 23, GOLD, style="bold",
                   width=326, anchor="mm", minimum=18)
    for i, key in enumerate(DISTRICTS):
        row = waterfront(locale, district_stages(frame.sites, key), key, phase, celestial=i == 0, scene=scene)
        y = 177 + i*286
        sheet.image.paste(Image.open(BytesIO(row)), (0, y))
        sheet.pen.line((10, y, WIDTH-10, y), GOLD, 1)
    sheet.image.paste(skyline(locale, frame.districts, phase, scene), (0, 1035))
    sheet.pen.rectangle((9, 9, WIDTH-10, 1272), outline=GOLD, width=2)
    return sheet.png()


def _event(loc, event):
    if event.project:
        key = "chronicle.cancelled" if event.kind == "cancelled" else "city."+event.kind
        description = message(loc, "city."+event.project.value) + " · " + message(loc, key)
    else:
        description = message(loc, "chronicle."+event.kind)
    return f"{discord.utils.format_dt(event.at, 'f')} · {description}"


def add_chronicle(group, service, respond, projects, capsules):
    @group.command(name="chronicle", description=command_description("city.chronicle"))
    async def chronicle(interaction: discord.Interaction):
        await show(interaction)

    @group.command(name="gallery", description=command_description("city.gallery"))
    async def gallery(interaction: discord.Interaction):
        await portraits_page(interaction)

    def picker(view, loc, terms, people, page):
        async def select(selection, identifier):
            await show(selection, page=page, number=identifier)

        def label(t):
            who = people.get(t.president)
            return who.name if who else message(loc, "chronicle.term", id=str(t.id))

        view.select("chronicle.pick", [(t.id, f"{_date(t.start)} · {label(t)}") for t in terms], select,
                    descriptions={t.id: message(loc, "chronicle.term", id=str(t.id)) for t in terms})

    @screen
    async def portraits_page(click, *, page=1):
        async with respond(click):
            loc = click.locale
            terms, more = await service.presidencies(click.guild_id, click.user.id, page)
            people = await portraits(click, (t.president for t in terms))
            view = Actions(click)
            picker(view, loc, terms, people, page)
            view.pages(portraits_page, page, more)
            view.button("ui.chronicle", chronicle.callback)
            view.button("ui.capsules", capsules.callback)
            lines = []
            for term in terms:
                status = message(loc, term_status(term, click.created_at))
                names = ", ".join(message(loc, "city."+key.value) for key in term.openings)
                lines.append(f"<@{term.president}> · {_date(term.start)} — {_date(term.end)} · {status}\n"
                             + (names or message(loc, "gallery.none")))
            hint = message(loc, "gallery.pick" if terms else "gallery.empty")
            draw = partial(gallery_card, loc, terms, people, page, click.created_at) if terms else None
            await reply(click, hint, *lines, title=message(loc, "ui.gallery"), view=view, draw=draw,
                        image_hint=hint if terms and len(people) == len({t.president for t in terms}) else None)

    @screen
    async def show(click, *, page=1, number=None, initial=False, phase=None):
        async with respond(click):
            loc = click.locale
            terms, more = await service.presidencies(click.guild_id, click.user.id, page)
            if number is None and terms:
                number = terms[0].id
            record = await service.chronicle(click.guild_id, click.user.id, number)
            term = record.term
            people = await portraits(click, (t.president for t in terms), photos=False)
            view = Actions(click)

            picker(view, loc, terms, people, page)
            view.pages(show, page, more)
            name = message(loc, "chronicle.first")
            if term:
                who = people.get(term.president)
                name = who.name if who else message(loc, "chronicle.term", id=str(term.id))
                heading = f"{message(loc, 'chronicle.president')} <@{term.president}>"
                if term.impeached:
                    heading += " · " + message(loc, "chronicle.early")
                heading += f"\n{discord.utils.format_dt(term.start, 'f')} → {discord.utils.format_dt(record.as_of, 'f')}"
                toggle = "chronicle.start" if not initial else (
                    "chronicle.finish" if record.as_of >= term.end else "chronicle.now")
                view.button(toggle, partial(show, page=page, number=term.id, initial=not initial, phase=phase),
                            style=discord.ButtonStyle.primary)
            else:
                heading = name
            view.button("chronicle.timeline", partial(timeline, number=number, selection=page, initial=initial,
                                                      all_time=not term, phase=phase))
            view.button("ui.projects", projects.callback)
            view.button("ui.gallery", partial(portraits_page, page=page), row=3)
            view.button("ui.capsules", capsules.callback, row=3)
            at = term.start if initial else record.as_of
            actual = phase or lighting(click, at)
            scene = await scenery(click, at)
            heading += "\n" + forecast(loc, scene)
            if getattr(getattr(click, "app_permissions", None), "attach_files", False):
                heading += "\n" + message(loc, "light."+actual)
                for mode in (*PHASES, None):
                    view.button("light."+(mode or "auto"),
                                partial(show, page=page, number=number, initial=initial, phase=mode), row=4,
                                style=discord.ButtonStyle.primary if phase == mode else discord.ButtonStyle.secondary)
            frame = record.start if initial else record.finish
            rows = [heading, _label(loc, record, initial)]
            for district, projects_in_row in DISTRICTS.items():
                values = district_stages(frame.sites, district)
                rows.append(" · ".join(message(loc, "city."+key.value) + " — " + message(loc, "city."+value)
                                       for key, value in zip(projects_in_row, values, strict=True)))
            rows.append(" · ".join(f"{key} {value}" for key, value in _summary(loc, record)))
            await reply(click, *rows, title=message(loc, "ui.chronicle"), view=view, image_hint=heading,
                        draw=partial(album, language_for_locale(loc), record, initial, name, actual, scene))

    @screen
    async def timeline(click, *, number, selection, initial, page=1, all_time=False, phase=None):
        async with respond(click):
            loc = click.locale
            record = await service.chronicle(click.guild_id, click.user.id, None if all_time else number,
                                             all_time=all_time)
            view = Actions(click)
            start = (page-1)*EVENTS_PER_PAGE
            events = record.events[start:start+EVENTS_PER_PAGE]
            view.pages(partial(timeline, number=number, selection=selection, initial=initial, all_time=all_time, phase=phase),
                       page, len(record.events) > start+EVENTS_PER_PAGE)
            if not all_time:
                view.button("chronicle.all", partial(timeline, number=number, selection=selection,
                                                     initial=initial, all_time=True, phase=phase))
            view.button("chronicle.back", partial(show, number=number, page=selection, initial=initial, phase=phase))
            heading = message(loc, "chronicle.all")
            if record.term:
                heading = f"{message(loc, 'chronicle.president')} <@{record.term.president}> · {_date(record.term.start)}"
            lines = [_event(loc, event) for event in events] or [message(loc, "chronicle.none")]
            await reply(click, heading, *lines, title=message(loc, "chronicle.timeline"), view=view)

    return chronicle, gallery
