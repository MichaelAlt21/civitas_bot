"""Send private Discord replies without parsing mentions or embedding links."""

import discord

from .controls import Actions
from .graphics import artwork, cards_enabled
from .localization import message

_NO_MENTIONS = discord.AllowedMentions.none()
_MESSAGE_LIMIT = 2000


def proportion_bar(value: int, total: int) -> str:
    """Render a ten-cell scale and its percentage using integer arithmetic."""
    if total <= 0:
        return "—"
    percent = value * 100 // total
    filled = min(10, (20 * value + total) // (2 * total))
    return f"{'▰' * filled}{'▱' * (10 - filled)}  {percent}%"


def via_menu(interaction):
    return getattr(interaction, "type", None) in (
        discord.InteractionType.component, discord.InteractionType.modal_submit,
    )


def navigation(interaction, view=None):
    if not via_menu(interaction) or not hasattr(interaction, "client"):
        return view
    command = interaction.client.tree.get_command("menu", guild=discord.Object(id=interaction.guild_id))
    if command:
        view = view or Actions(interaction)
        button = discord.ui.Button(label=message(interaction.locale, "ui.home"), emoji="🏠", row=2)
        button.callback = command.callback
        view.add_item(button)
        extras = getattr(interaction, "extras", {})
        page = extras.get("agenda_page")
        section = "inbox" if page is not None else extras.get("menu_section")
        if section:
            async def back(click):
                from .menu import show_menu

                client = click.client
                await show_menu(click, client.tree, client.guild_scope, client.guide_staff, client.agenda_service,
                                  section=section, page=page or 0, focus=extras.get("agenda_focus"))

            key = "desk.back" if section == "inbox" else "desk.section"
            back_button = discord.ui.Button(label=message(interaction.locale, key), emoji="↩️", row=2)
            back_button.callback = back
            view.add_item(back_button)
    return view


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
            await interaction.followup.send(
                embed=embed, ephemeral=True, allowed_mentions=_NO_MENTIONS,
                view=navigation(interaction, view), **files,
            )
            return
        draw = None
    await send_lines(interaction, *parts, ephemeral=True, view=view, title=title, draw=draw, color=color)


async def send_lines(
    interaction: discord.Interaction, *parts: str, ephemeral: bool, view: discord.ui.View | None = None,
    title=None, draw=None, color=0xD9B66F,
) -> None:
    page = ""
    for part in parts:
        candidate = f"{page}\n{part}" if page else part
        if page and len(candidate.encode("utf-16-le")) // 2 > _MESSAGE_LIMIT:
            await _send_page(interaction, page, ephemeral=ephemeral, title=title, color=color)
            page = part
        else:
            page = candidate
    if page:
        await _send_page(interaction, page, ephemeral=ephemeral, view=view, title=title,
                         color=color, draw=draw, last=True)


async def _send_page(
    interaction: discord.Interaction, content: str, *, ephemeral: bool, view: discord.ui.View | None = None,
    title=None, draw=None, color=0xD9B66F, last=False,
) -> None:
    if ephemeral and last:
        view = navigation(interaction, view)
    if cards_enabled(interaction):
        embed = discord.Embed(title=title, description=content, colour=color)
        embed.set_author(name="C I V I T A S")
        files = await artwork(interaction, embed, draw)
        await interaction.followup.send(
            embed=embed, ephemeral=ephemeral, allowed_mentions=_NO_MENTIONS, **files,
            **({"view": view} if view is not None and view.children else {}),
        )
        return
    await interaction.followup.send(
        content, ephemeral=ephemeral, allowed_mentions=_NO_MENTIONS, suppress_embeds=True,
        **({"view": view} if view is not None and view.children else {}),
    )
