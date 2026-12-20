"""Per-view return paths. Store read handlers and identifiers, never rendered data."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from functools import wraps
from inspect import signature

import discord

from .localization import message
from .panel import private_source


@dataclass(frozen=True)
class Destination:
    load: Callable[..., Awaitable[None]]
    args: tuple
    kwargs: dict
    page: int = 0


def remember(interaction, load, *args, **kwargs):
    getattr(interaction, "extras", {})["destination"] = Destination(load, args, kwargs)


def screen(load):
    """Opt in only reads that recheck access on the new interaction."""
    # discord.py inspects the wrapper in this module, including postponed annotations.
    params = signature(load, eval_str=True)

    @wraps(load)
    async def open_screen(interaction, *args, **kwargs):
        # Selects pass IDs positionally, refresh buttons use keyword arguments.
        values = params.bind(interaction, *args, **kwargs)
        values.apply_defaults()
        remember(interaction, load, *values.args[1:], **values.kwargs)
        return await load(interaction, *args, **kwargs)

    open_screen.__signature__ = params
    return open_screen


def inherit(view, interaction):
    # Discord creates a new interaction for every click and form submission.
    if private_source(interaction) and hasattr(view, "trail") and hasattr(interaction, "extras"):
        interaction.extras.setdefault("trail", view.trail)


def set_page(view, index):
    if getattr(view, "has_destination", False) and view.trail[-1].page != index:
        view.trail = (*view.trail[:-1], replace(view.trail[-1], page=index))


def bind(interaction, view, *, row=2, home=False, can_leave=None):
    """Give the next click a bounded path and this screen a one-step Back."""
    extras = getattr(interaction, "extras", {})
    parents = () if home else extras.get("trail", ())
    current = extras.get("destination")
    view.has_destination = current is not None
    if current:
        current = replace(current, page=extras.get("text_page", 0))
        if parents and parents[-1] == current:
            parents = parents[:-1]  # Refreshing a card is not a new step.
        view.trail = (*parents, current)[-20:]
    else:
        # A form, confirmation or result can return to the last safe read.
        view.trail = parents
    if not parents:
        return

    async def back(click):
        if view.is_finished() or (can_leave and not can_leave()):
            await click.response.defer()
            return
        view.stop()  # Retire pending confirmations and their timeouts before reloading.
        target = parents[-1]
        click.extras.update(trail=parents[:-1], destination=target, text_page=target.page)
        await target.load(click, *target.args, **target.kwargs)

    button = discord.ui.Button(label=message(interaction.locale, "ui.back"), emoji="⬅️", row=row)
    button.callback = back
    view.add_item(button)
