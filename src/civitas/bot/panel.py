"""Transport for the player's private Discord screen."""

import discord


def via_menu(interaction):
    return getattr(interaction, "type", None) in (
        discord.InteractionType.component, discord.InteractionType.modal_submit,
    )


def private_source(interaction) -> bool:
    # A component can also belong to a public election or treasury post.
    # Never edit it with the clicking player's data. A standalone modal
    # likewise has no message to update.
    source = getattr(interaction, "message", None)
    return via_menu(interaction) and getattr(getattr(source, "flags", None), "ephemeral", False) is True


async def defer_reply(interaction, *, private=True):
    if private and private_source(interaction):
        await interaction.response.defer()
    elif private:
        await interaction.response.defer(ephemeral=True, thinking=True)
    else:
        await interaction.response.defer(thinking=True)


def replacement(*, content=None, embed=None, view=None, file=None, allowed_mentions=None):
    """Omitted edit fields would retain the previous card, files or controls."""
    return dict(content=content, embed=embed, view=view, attachments=[file] if file else [],
                allowed_mentions=allowed_mentions or discord.AllowedMentions.none())


async def reply(interaction, content=None, *, deferred=False, ephemeral=True, **options):
    if ephemeral and private_source(interaction):
        edit = interaction.edit_original_response if deferred else interaction.response.edit_message
        options.pop("suppress_embeds", None)
        return await edit(**replacement(content=content, **options))
    send = interaction.followup.send if deferred else interaction.response.send_message
    if content is not None:
        return await send(content, ephemeral=ephemeral, **options)
    return await send(ephemeral=ephemeral, **options)
