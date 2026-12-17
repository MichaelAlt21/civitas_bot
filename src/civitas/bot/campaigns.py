"""Private nomination boards and guided entry of external poll results."""

from functools import partial

import discord

from civitas.domain.government import OfficeKind

from .controls import Actions, Field, Form, confirm_action
from .localization import message
from .responses import send_private_lines


def _office(click, office):
    return message(click.locale, f"government.office.{office.value.lower()}")


def _safe(text):
    return discord.utils.escape_mentions(discord.utils.escape_markdown(text))


def platforms(entries):
    return [f"**<@{p.user_id}>**\n{_safe(p.text)}" for p in entries]


def campaign_views(service, respond, ballots, details, protocol_actions):
    async def choose(click):
        view = Actions(click)
        for office in OfficeKind:
            view.button(f"government.office.{office.value.lower()}", partial(board, office=office))
        view.button("poll.ballots", ballots)
        await click.response.send_message(message(click.locale, "campaign.intro"), ephemeral=True, view=view)

    async def board(click, *, office, page=0):
        async with respond(click):
            snapshot = await service.campaigns(click.guild_id, click.user.id, office)
            entries = snapshot.entries
            start = min(page, max(0, (len(entries) - 1) // 2)) * 2
            view = Actions(click)
            mine = next((p for p in entries if p.user_id == click.user.id), None)
            title = _office(click, office)
            edit_key = "campaign.edit" if mine else "campaign.run"

            async def preview(request, body=None):
                async def save(confirm):
                    async with respond(confirm):
                        await service.change_campaign(confirm.guild_id, confirm.user.id, snapshot, body)
                        panel = Actions(confirm)
                        panel.button("campaign.title", partial(board, office=office))
                        await send_private_lines(confirm, title, message(confirm.locale, "campaign.saved"), view=panel)

                prompt = message(request.locale, "campaign.remove") + "?"
                if body is not None:
                    prompt = message(request.locale, "campaign.preview") + "\n" + _safe(body)
                await confirm_action(request, f"**{title}**\n{prompt}", save)

            async def edit(request):
                field = Field("campaign.text", 600, paragraph=True, default=mine.text if mine else None)
                await request.response.send_modal(Form(request, message(request.locale, edit_key), (field,), preview))

            async def verify(request, reason):
                ids = tuple(p.user_id for p in entries)

                async def start_vote(confirm):
                    async with respond(confirm):
                        record = await service.open_election(
                            confirm.guild_id, confirm.user.id, office=office, candidate_user_ids=ids,
                            reason=reason, idempotency_key=str(confirm.id), board=snapshot,
                        )
                        await send_private_lines(confirm, *details(confirm.locale, record),
                                                 view=protocol_actions(confirm, record))

                await confirm_action(request, "\n".join([
                    title, message(request.locale, "campaign.verify"),
                    " · ".join(f"<@{i}>" for i in ids), _safe(reason),
                ]), start_vote)

            async def open_form(request):
                await request.response.send_modal(Form(request, message(request.locale, "campaign.open"),
                                                      (Field("ui.reason"),), verify))

            view.button(edit_key, edit, style=discord.ButtonStyle.primary)
            if mine:
                view.button("campaign.remove", preview)
            if snapshot.can_open:
                view.button("campaign.open", open_form, style=discord.ButtonStyle.success)
            view.button("ui.refresh", partial(board, office=office, page=page))
            if start:
                view.button("guide.previous", partial(board, office=office, page=start // 2 - 1), row=3)
            if start + 2 < len(entries):
                view.button("guide.next", partial(board, office=office, page=start // 2 + 1), row=3)
            checks = []
            if snapshot.minimum:
                checks.append(message(click.locale, "campaign.readiness", n=snapshot.electorate,
                                      minimum=snapshot.minimum, q=snapshot.quorum, k=snapshot.independent))
                checks.extend("• " + message(click.locale, "campaign.need_" + reason, id=snapshot.previous)
                              for reason in snapshot.checklist)
                if snapshot.can_open:
                    checks.append(message(click.locale, "campaign.ready"))
            await send_private_lines(
                click, f"**{title}**", message(click.locale, "campaign.count", seats=str(snapshot.seats),
                                               n=str(len(entries))), *checks, *platforms(entries[start:start+2]), view=view,
            )

    async def publish(click, *, record):
        async def review(request, link):
            async def bind(confirm):
                async with respond(confirm):
                    updated = await service.publish_ballot(confirm.guild_id, confirm.user.id, record.id, link)
                    await send_private_lines(confirm, *details(confirm.locale, updated),
                                             view=protocol_actions(confirm, updated))

            await confirm_action(request, f"#{record.id} · " + message(request.locale, "campaign.bind")
                                 + "\n" + _safe(link), bind)

        await click.response.send_modal(Form(click, message(click.locale, "campaign.link"),
                                             (Field("ui.source", 500),), review))

    return choose, publish


async def guided_tally(click, *, record, submit, people=None):
    candidates = record.candidate_discord_user_ids
    title = message(click.locale, "campaign.tally") + f" #{record.id}"
    url = record.ballot_url or (record.protocol.source_url if record.protocol else None)

    async def begin(request, source, participants, reason):
        async def step(current, counts):
            if participants > len(record.eligible_citizen_ids):
                await current.response.send_message(message(current.locale, "campaign.invalid"), ephemeral=True)
                return
            offset = len(counts)
            batch = candidates[offset:offset+5]
            if not batch:
                async def save(confirm):
                    tally = ",".join(f"{uid}={n}" for uid, n in zip(candidates, counts, strict=True))
                    await submit(confirm, record.id, source, participants, tally, reason)

                summary = message(current.locale, "campaign.totals", n=str(participants),
                                  q=str(record.quorum), a=str(participants - sum(counts)))
                await confirm_action(current, "\n".join([
                    title, message(current.locale, "campaign.check"), summary,
                    *(f"<@{uid}> · {n}" for uid, n in zip(candidates, counts, strict=True)),
                    f"<{source}>", _safe(reason),
                ]), save)
                return

            async def enter(next_click):
                async def collect(submission, *votes):
                    if sum(counts) + sum(votes) > participants:
                        await submission.response.send_message(message(submission.locale, "campaign.invalid"),
                                                               ephemeral=True, view=view)
                        return
                    await step(submission, counts + votes)

                fields = []
                for i, uid in enumerate(batch, offset + 1):
                    guild = getattr(next_click, "guild", None)
                    member = guild.get_member(uid) if guild else None
                    name = member.display_name if member and isinstance(member.display_name, str) else str(uid)
                    if people and uid in people:
                        name = people[uid].name
                    short = name.encode("utf-16-le")[:76].decode("utf-16-le", errors="ignore")
                    fields.append(Field("campaign.votes", 10, number=True, label=f"{i} · {short}"))
                await next_click.response.send_modal(Form(next_click, title, tuple(fields), collect))

            view = Actions(current)
            view.button("campaign.votes", enter, style=discord.ButtonStyle.primary)
            await current.response.send_message(
                title + "\n" + "\n".join(f"{i} · <@{uid}>" for i, uid in enumerate(batch, offset + 1)),
                ephemeral=True, view=view, allowed_mentions=discord.AllowedMentions.none(),
            )

        await step(request, ())

    await click.response.send_modal(Form(click, title, (
        Field("ui.source", 500, default=url), Field("ui.participants", 10, number=True), Field("ui.reason"),
    ), begin))
