"""Time capsule shelf, private draft and explicit publication consent."""

from functools import partial

import discord

from .archive_art import capsule_card
from .history import screen
from .controls import Actions, Field, Form
from .localization import command_description, message
from .responses import send_private_lines as reply


def _status(loc, item):
    if item.opened_at:
        return message(loc, "capsule.open")
    return message(loc, "capsule.sealed", done=str(item.elapsed), total=str(item.wait_terms))


def _author(loc, item):
    return message(loc, "capsule.by", id=str(item.id), author=str(item.author),
                   date=discord.utils.format_dt(item.sealed_at, "D"))


def _safe(body):
    return discord.utils.escape_markdown(discord.utils.escape_mentions(body))


def add_capsules(group, service, respond, projects):
    @group.command(name="capsules", description=command_description("city.capsules"))
    async def capsules(interaction: discord.Interaction):
        await shelf(interaction)

    @screen
    async def shelf(click, *, page=1):
        async with respond(click):
            loc = click.locale
            items, more = await service.capsules(click.guild_id, click.user.id, page)
            view = Actions(click)
            view.select("capsule.choose", [(item.id, f"№ {item.id} · {_status(loc, item)}") for item in items],
                        partial(detail, page=page))
            view.pages(shelf, page, more)
            view.button("capsule.write", choose, style=discord.ButtonStyle.primary)
            view.button("ui.refresh", partial(shelf, page=page))
            view.button("ui.projects", projects.callback)
            lines = [f"{_author(loc, item)}\n{_status(loc, item)}" for item in items]
            await reply(click, message(loc, "capsule.info"), *(lines or [message(loc, "capsule.empty")]),
                        title=message(loc, "ui.capsules"), view=view)

    @screen
    async def detail(click, number, *, page=1):
        async with respond(click):
            await display(click, number, page)

    async def display(click, number, page):
        item = await service.capsule(click.guild_id, click.user.id, number)
        loc = click.locale
        status = _status(loc, item)
        lines = [_author(loc, item), status]
        if item.opened_at:
            lines.append(discord.utils.format_dt(item.opened_at, "f"))
            lines.append(_safe(item.body))
        else:
            lines.append(message(loc, "capsule.info"))
        view = Actions(click)
        view.button("ui.capsules", partial(shelf, page=page))
        if not item.opened_at:
            view.button("ui.refresh", partial(detail, number=number, page=page))
        if service.can_withdraw(click.guild_id, click.user.id, item):
            async def remove(confirm):
                async with respond(confirm):
                    await service.withdraw_capsule(confirm.guild_id, confirm.user.id, number)
                    back = Actions(confirm)
                    back.button("ui.capsules", capsules.callback)
                    await reply(confirm, message(confirm.locale, "capsule.removed"), view=back)

            view.confirm("capsule.remove", message(loc, "capsule.confirm", id=str(number)), remove)
        await reply(click, *lines, title=message(loc, "ui.capsules"), view=view,
                    draw=partial(capsule_card, loc, number, item.elapsed, item.wait_terms, status))

    @screen
    async def choose(click):
        async with respond(click):
            loc = click.locale
            view = Actions(click)
            view.select("capsule.when", [(n, message(loc, "capsule.option", n=str(n)))
                                         for n in service.capsule_terms], editor)
            view.button("ui.capsules", capsules.callback)
            await reply(click, message(loc, "capsule.info"), message(loc, "capsule.when"), view=view)

    async def editor(click, terms, previous=None):
        async def preview(submission, body):
            async with respond(submission):
                loc = submission.locale
                view = Actions(submission)

                async def seal(confirm):
                    async with respond(confirm):
                        number = await service.seal(confirm.guild_id, confirm.user.id, terms, body, str(submission.id))
                        view.stop()
                        await display(confirm, number, 1)

                async def edit(choice):
                    await editor(choice, terms, body)

                view.button("capsule.seal", seal, style=discord.ButtonStyle.success)
                view.button("paper.edit", edit)
                view.button("ui.capsules", capsules.callback)
                await reply(submission, message(loc, "capsule.preview", n=str(terms)), _safe(body), view=view)

        await click.response.send_modal(Form(click, message(click.locale, "capsule.write"),
                                             (Field("capsule.body", 600, paragraph=True, default=previous),), preview))

    return capsules
