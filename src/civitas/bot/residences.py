"""Private residence browser, collection and guest controls."""

from functools import partial, wraps

import discord
from discord import app_commands

from civitas.app.citizens import CitizenshipAccessError
from civitas.app.residences import ResidenceError, SLOTS, THEMES

from .history import screen
from .controls import Actions, confirm_action
from .panel import defer_reply
from .lighting import lighting
from .localization import command_description, message
from .property_library import listing_name, localized, piece_art
from .portraits import portraits
from .residence_art import interior_card, exhibit_card
from .responses import send_private_lines

PAGE = 8


def _text(click, key, **fields):
    return message(click.locale, "home." + key, **fields)


def _name(click, name):
    return discord.utils.escape_markdown(" ".join(listing_name(name, click.locale).split()))


def _page(items, page):
    return items[(page-1)*PAGE:page*PAGE]


def add_residences(assets, service):
    def respond(action):
        @wraps(action)
        async def run(click, *args, **kwargs):
            await defer_reply(click)
            try:
                await action(click, *args, **kwargs)
                return
            except ResidenceError as error:
                error_text = _text(click, str(error))
            except CitizenshipAccessError as error:
                error_text = message(click.locale, f"access.{error.reason.value}")
            panel = Actions(click)
            panel.button("home.title", directory)
            await send_private_lines(click, error_text, view=panel)
        return run

    @screen
    @respond
    async def directory(click, *, page=1):
        addresses = await service.homes.addresses(click.guild_id, click.user.id)
        rows = _page(addresses, page)
        panel = Actions(click)
        lines = [_text(click, "welcome" if addresses else "empty")]
        options = []
        for a in rows:
            label = _text(click, "mine" if a.mine else "visit")
            host = "" if a.mine else f" · <@{a.owner}>"
            lines.append(f"**{_name(click, a.name)}** · {label}{host} · #{a.id}")
            options.append((a.id, f"#{a.id} · {label} · {listing_name(a.name, click.locale)}"))
        panel.select("home.pick", options, open_room)
        panel.pages(directory, page, len(addresses) > page*PAGE)
        panel.button("home.collection", collection, style=discord.ButtonStyle.primary)
        panel.button("ui.catalog", assets.get_command("catalog").callback)
        await send_private_lines(click, *lines, title=_text(click, "title"), view=panel)

    @screen
    @respond
    async def collection(click, *, page=1):
        pieces = await service.homes.collection(click.guild_id, click.user.id)
        rows = _page(pieces, page)
        panel = Actions(click)
        lines = []
        for p in rows:
            status = _text(click, "on_show" if p.slot else "stored")
            lines.append(f"#{p.id} · **{_name(click, p.name)}** · {status}")
        panel.select("home.inspect", ((p.id, f"#{p.id} · {listing_name(p.name, click.locale)}") for p in rows),
                     partial(inspect, page=page))
        panel.pages(collection, page, page*PAGE < len(pieces))
        panel.button("home.title", directory)
        panel.button("ui.catalog", assets.get_command("catalog").callback)
        await send_private_lines(click, *(lines or [_text(click, "no_pieces")]),
                                 title=_text(click, "collection"), view=panel)

    @screen
    @respond
    async def inspect(click, item_id, *, home_id=None, page=1):
        panel = Actions(click)
        if home_id is None:
            pieces = await service.homes.collection(click.guild_id, click.user.id)
            panel.button("home.collection", partial(collection, page=page))
        else:
            room = await service.homes.visit(click.guild_id, click.user.id, home_id)
            pieces = room.display
            panel.button("home.room", partial(open_room, home_id=home_id))
        original = next((p for p in pieces if p.id == item_id), None)
        if not original:
            raise ResidenceError("piece_missing")
        p = localized(original, click.locale)
        date = p.issued.strftime("%d.%m.%Y")
        panel.button("home.title", directory)
        await send_private_lines(
            click, _text(click, "provenance", id=p.id, date=date, n=p.transfers),
            discord.utils.escape_markdown(p.purpose), title=p.name, view=panel,
            draw=partial(exhibit_card, click.locale, piece_art(original), p.name, p.id, date, p.transfers),
        )

    @screen
    @respond
    async def open_room(click, home_id, *, mode="room", slot=None, page=1):
        await render(click, home_id, mode, slot, page)

    async def render(click, home_id, mode="room", slot=None, page=1, notice=None):
        room = await service.homes.visit(click.guild_id, click.user.id, home_id,
                                         inventory=slot is not None, guests=mode == "guests")
        loc = click.locale
        address = room.address
        if not address.mine and mode != "room":
            raise ResidenceError("denied")
        panel = Actions(click)
        back = partial(open_room, home_id=home_id)
        name = listing_name(address.name, loc)
        lines = [notice] if notice else []
        lines.append(_text(click, "host", id=address.owner) + " · " + _text(click, room.theme))
        placed = {p.slot: p for p in room.display}
        drawing = None

        @respond
        async def change(action, operation, args, key, fields, *, next_mode="room"):
            await operation(action.guild_id, action.user.id, home_id, room.revision, *args)
            await render(action, home_id, next_mode, notice=_text(action, key, **fields))

        if mode != "room":
            panel.button("home.room", back)
        if mode in ("room", "arrange") and slot is None:
            for i in SLOTS:
                item = _name(click, placed[i].name) if i in placed else _text(click, "vacant")
                lines.append(f"**{_text(click, f'slot{i}')}** · {item}")
            details = tuple((i, piece_art(p), listing_name(p.name, loc)) for i, p in placed.items())
            drawing = partial(interior_card, loc, name, home_id, room.theme, lighting(click), details)

        if mode == "room":
            panel.select("home.inspect", ((p.id, listing_name(p.name, loc)) for p in room.display),
                         partial(inspect, home_id=home_id))
            if address.mine:
                panel.button("home.arrange", partial(back, mode="arrange"), style=discord.ButtonStyle.primary)
                panel.button("home.style", partial(back, mode="style"))
                panel.button("home.guests", partial(back, mode="guests"))
            else:
                panel.confirm("home.leave", _text(click, "leave_confirm"),
                              partial(leave, home_id=home_id, revision=room.revision))
        elif mode == "style":
            lines.append(_text(click, "styles"))
            for theme in THEMES:
                if theme != room.theme:
                    panel.button("home."+theme, partial(change, operation=service.homes.style,
                                 args=(theme,), key="saved", fields={}), row=3)
        elif mode == "arrange" and slot is None:
            lines.append(_text(click, "placement"))
            for i in SLOTS:
                panel.button(f"home.slot{i}", partial(back, mode=mode, slot=i), row=3)
        elif mode == "arrange":
            current = _name(click, placed[slot].name) if slot in placed else _text(click, "vacant")
            lines.append(f"**{_text(click, f'slot{slot}')}** · {current}")
            lines.append(_text(click, "available"))
            items = [p for p in room.inventory if p.slot != slot]
            rows = _page(items, page)
            async def display(selection, number):
                item = next(p for p in rows if p.id == number)
                await change(selection, service.homes.furnish, (slot, number), "placed",
                             {"name": _name(selection, item.name)})

            panel.select("home.choose_piece", ((p.id, f"#{p.id} · {listing_name(p.name, loc)}") for p in rows),
                         display, descriptions={p.id: _text(click, f"slot{p.slot}" if p.slot else "stored")
                                                for p in rows})
            panel.pages(partial(back, mode=mode, slot=slot), page, len(items) > page*PAGE)
            if slot in placed:
                panel.button("home.clear", partial(change, operation=service.homes.furnish,
                             args=(slot, None), key="removed", fields={}), row=3)
            panel.button("home.arrange", partial(back, mode="arrange"), row=3)
            panel.button("ui.catalog", assets.get_command("catalog").callback, row=3)
        elif mode == "guests":
            lines.append(_text(click, "invite_help"))
            picker = discord.ui.UserSelect(placeholder=_text(click, "invite"), row=3)

            async def invite(selection):
                uid = picker.values[0].id
                await confirm_action(selection, _text(selection, "invite_confirm", id=uid,
                                     name=_name(selection, address.name)),
                                     partial(change, operation=service.homes.invite, args=(uid,),
                                             key="invited", fields={"id": uid}, next_mode="guests"))
            picker.callback = invite
            panel.add_item(picker)
            rows = _page(room.guests, page)
            if rows:
                lines.append(" · ".join(f"{n}. <@{uid}>" for n, uid in enumerate(rows, 1)))

            async def revoke(selection, uid):
                await confirm_action(selection, _text(selection, "revoke_confirm", id=uid),
                                     partial(change, operation=service.homes.remove, args=(uid,),
                                             key="revoked", fields={}, next_mode="guests"))
            people = await portraits(click, rows, photos=False)
            panel.select("home.revoke", (
                (uid, f"{n}. " + (people[uid].name if uid in people else f"#{uid}"))
                for n, uid in enumerate(rows, 1)
            ), revoke)
            panel.pages(partial(back, mode="guests"), page, len(room.guests) > page*PAGE)

        panel.button("home.title", directory)
        await send_private_lines(click, *lines, title=f"{name} · #{home_id}", view=panel, draw=drawing)

    @respond
    async def leave(click, *, home_id, revision):
        await service.homes.remove(click.guild_id, click.user.id, home_id, revision, click.user.id)
        panel = Actions(click)
        panel.button("home.title", directory)
        await send_private_lines(click, _text(click, "revoked"), view=panel)

    @assets.command(name="homes", description=command_description("assets.homes"))
    @app_commands.describe(home_id=command_description("assets.home_id"))
    async def homes(interaction: discord.Interaction, home_id: app_commands.Range[int, 1] | None = None):
        if home_id is None:
            await directory(interaction)
        else:
            await open_room(interaction, home_id)

    homes.extras["collection"] = collection
    return homes
