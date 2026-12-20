"""Send private Discord replies without parsing mentions or embedding links."""

import asyncio
from functools import partial

import discord

from .controls import Actions, navigation
from .graphics import artwork, cards_enabled
from .history import set_page
from .panel import defer_reply, reply

_NO_MENTIONS = discord.AllowedMentions.none()
_MESSAGE_LIMIT = 2000


def proportion_bar(value: int, total: int) -> str:
    """Render a ten-cell scale and its percentage using integer arithmetic."""
    if total <= 0:
        return "—"
    percent = value * 100 // total
    filled = min(10, (20 * value + total) // (2 * total))
    return f"{'▰' * filled}{'▱' * (10 - filled)}  {percent}%"


async def send_private_lines(
    interaction: discord.Interaction, *parts: str, view: discord.ui.View | None = None,
    title=None, draw=None, color=0xD9B66F, image_hint=None,
) -> None:
    # Illustrated lists use the picker for accessible row details. If rendering
    # fails, keep the complete paginated text instead of a dangling hint.
    if image_hint and cards_enabled(interaction):
        embed = discord.Embed(title=title, description=image_hint, colour=color)
        files = await artwork(interaction, embed, draw)
        if files:
            await reply(
                interaction, deferred=True, embed=embed, allowed_mentions=_NO_MENTIONS,
                view=navigation(interaction, view), **files,
            )
            return
        draw = None
    await send_lines(interaction, *parts, ephemeral=True, view=view, title=title, draw=draw, color=color)


def _pages(parts):
    pages = []
    page = ""
    for part in parts:
        candidate = f"{page}\n{part}" if page else part
        if page and len(candidate.encode("utf-16-le")) // 2 > _MESSAGE_LIMIT:
            pages.append(page)
            page = part
        else:
            page = candidate
        while len(page.encode("utf-16-le")) > 2 * _MESSAGE_LIMIT:
            chunk = page.encode("utf-16-le")[:2 * _MESSAGE_LIMIT].decode("utf-16-le", errors="ignore")
            pages.append(chunk)
            page = page[len(chunk):]
    if page:
        pages.append(page)
    return pages


async def send_lines(
    interaction: discord.Interaction, *parts: str, ephemeral: bool, view: discord.ui.View | None = None,
    title=None, draw=None, color=0xD9B66F,
) -> None:
    pages = _pages(parts)
    if not pages:
        return
    if not ephemeral:
        for part in pages[:-1]:
            await _send_page(interaction, part, ephemeral=False, title=title, color=color)
        await _send_page(interaction, pages[-1], ephemeral=False, view=view, title=title, color=color, draw=draw)
        return

    index = min(getattr(interaction, "extras", {}).get("text_page", 0), len(pages) - 1)
    if len(pages) > 1:
        view = view or Actions(interaction)
        previous = discord.ui.Button(emoji="◀️", row=2, disabled=index == 0)
        position = discord.ui.Button(label=f"{index + 1} / {len(pages)}", row=2, disabled=True)
        forward = discord.ui.Button(emoji="▶️", row=2, disabled=index == len(pages) - 1)
        lock = asyncio.Lock()

        async def turn(click, delta):
            nonlocal index
            await defer_reply(click)
            async with lock:
                index = max(0, min(index + delta, len(pages) - 1))
                previous.disabled = index == 0
                forward.disabled = index == len(pages) - 1
                set_page(view, index)
                position.label = f"{index + 1} / {len(pages)}"
                await _send_page(click, pages[index], ephemeral=True, view=view, title=title, color=color, draw=draw)

        previous.callback = partial(turn, delta=-1)
        forward.callback = partial(turn, delta=1)
        for item in (previous, position, forward):
            view.add_item(item)
    await _send_page(interaction, pages[index], ephemeral=True, view=navigation(interaction, view),
                     title=title, color=color, draw=draw)


async def _send_page(
    interaction: discord.Interaction, content: str, *, ephemeral: bool, view: discord.ui.View | None = None,
    title=None, draw=None, color=0xD9B66F,
) -> None:
    if cards_enabled(interaction):
        embed = discord.Embed(title=title, description=content, colour=color)
        embed.set_author(name="C I V I T A S")
        files = await artwork(interaction, embed, draw)
        await reply(
            interaction, deferred=True, embed=embed, ephemeral=ephemeral, allowed_mentions=_NO_MENTIONS, **files,
            **({"view": view} if view is not None and view.children else {}),
        )
        return
    await reply(
        interaction, content, deferred=True, ephemeral=ephemeral, allowed_mentions=_NO_MENTIONS, suppress_embeds=True,
        **({"view": view} if view is not None and view.children else {}),
    )
