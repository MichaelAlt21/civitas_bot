"""Short-lived, bounded lookups for the visible part of a Discord card."""

import asyncio
from dataclasses import dataclass

import discord
from aiohttp import ClientError


@dataclass(frozen=True)
class Portrait:
    name: str
    image: bytes | None = None


def can_attach(interaction):
    permissions = getattr(interaction, "app_permissions", None)
    return bool(permissions and permissions.embed_links and permissions.attach_files)


async def _read(asset):
    try:
        async with asyncio.timeout(1.6):
            return await asset.replace(size=256, format="png").read()
    except (discord.DiscordException, ClientError, TimeoutError, OSError):
        return None


async def passport_images(interaction):
    if not can_attach(interaction):
        return None, None

    async def emblem():
        guild = getattr(interaction, "guild", None)
        if not isinstance(guild, discord.Guild):
            return None
        try:
            async with asyncio.timeout(2):
                for emoji in await guild.fetch_emojis():
                    if emoji.name == "civitas_passport" and not emoji.animated and emoji.available:
                        return await emoji.read()
        except (discord.DiscordException, ClientError, TimeoutError, OSError):
            return None
        return None

    return await asyncio.gather(_read(interaction.user.display_avatar), emblem())


async def portraits(interaction, ids, *, photos=True):
    """Resolve display names even when the privileged members intent is disabled."""
    guild = getattr(interaction, "guild", None)
    result = {}
    slots = asyncio.Semaphore(4)

    async def resolve(uid):
        member = guild.get_member(uid) if guild else None
        if interaction.user.id == uid:
            member = interaction.user
        if member is not None:
            result[uid] = Portrait(member.display_name)
        async with slots:
            if member is None and isinstance(guild, discord.Guild):
                try:
                    member = await guild.fetch_member(uid)
                except (discord.DiscordException, ClientError, TimeoutError, OSError):
                    return
            if member is None:
                return
            result[uid] = Portrait(member.display_name)
            if photos:
                result[uid] = Portrait(member.display_name, await _read(member.display_avatar))

    if can_attach(interaction):
        try:
            async with asyncio.timeout(2.5):
                async with asyncio.TaskGroup() as tasks:
                    for uid in set(ids) - {None}:
                        tasks.create_task(resolve(uid))
        except TimeoutError:
            pass
    return result
