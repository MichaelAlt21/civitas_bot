"""Follow the same private message through a long text response."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord


async def remaining_pages(request):
    request.followup.send.assert_awaited_once()
    view = request.followup.send.await_args.kwargs["view"]
    forward = next(item for item in view.children if str(getattr(item, "emoji", "")) == "▶️")
    pages = []
    while not forward.disabled:
        click = SimpleNamespace(
            type=discord.InteractionType.component, message=SimpleNamespace(flags=discord.MessageFlags(ephemeral=True)),
            user=request.user, guild_id=request.guild_id, locale=request.locale,
            response=SimpleNamespace(defer=AsyncMock()), edit_original_response=AsyncMock(),
        )
        assert await view.interaction_check(click)
        await forward.callback(click)
        click.response.defer.assert_awaited_once_with()
        click.edit_original_response.assert_awaited_once()
        data = click.edit_original_response.await_args.kwargs
        assert data["view"] is view and data["allowed_mentions"].to_dict() == {"parse": []}
        assert len(data["content"].encode("utf-16-le")) <= 4000
        pages.append(data["content"])
        assert len(pages) < 20
    return pages
