"""Short, actor-bound steps for judges. Only the final confirmation calls the case service."""

from datetime import datetime, timedelta, timezone
from functools import partial

import discord

from civitas.app.court_cases import ACT_DECISION_REASON_MAX_LENGTH
from civitas.domain.court_sanctions import ARTICLE_MAX_LENGTH, CUSTODY_RANGE, FINE_RANGE, SanctionTerm

from .controls import Actions, Field, Form, confirm_action, private_panel
from .localization import message


async def hearing_picker(click, *, case_id, schedule):
    offset = getattr(getattr(click, "client", None), "city_utc_offset", 3)
    zone = timezone(timedelta(hours=offset))
    now = click.created_at.astimezone(zone)
    slots = {}
    for day in range(3):
        for hour in (18, 19, 20, 21):
            at = (now + timedelta(days=day)).replace(hour=hour, minute=0, second=0, microsecond=0)
            if at > now:
                slots[int(at.timestamp())] = at

    async def select(request, stamp):
        at = slots[stamp]
        await confirm_action(request, message(request.locale, "judge.when", id=case_id,
                             at=discord.utils.format_dt(at, "F")),
                             partial(schedule, case_id=case_id, hearing_at=at.isoformat()))

    panel = Actions(click)
    panel.select("ui.hearing", ((key, at.strftime("%d.%m · %H:%M")) for key, at in slots.items()), select)
    panel.form("judge.other", schedule, case_id, Field("ui.date", 50, placeholder=now.isoformat(timespec="minutes")))
    await click.response.send_message(message(click.locale, "judge.times", id=case_id, zone=f"UTC{offset:+}"),
                                      view=panel, ephemeral=True)


async def sentence_editor(click, case_id, reason, article, *, commit, fine=None, custody=None):
    loc = click.locale
    panel = Actions(click)
    values = {"fine": fine, "custody": custody}
    lines = [message(loc, "judge.sentence", id=case_id), discord.utils.escape_markdown(reason)]
    if article:
        lines.append(discord.utils.escape_markdown(article))

    async def edit(request, _, amount, minimum, maximum, *, kind):
        term = SanctionTerm(amount, minimum, maximum)
        error = not term.fits(FINE_RANGE if kind == "fine" else CUSTODY_RANGE)
        if error:
            await request.response.send_message(message(request.locale, "judge.range"), ephemeral=True)
            return
        await sentence_editor(request, case_id, reason, article, commit=commit, **(values | {kind: term}))

    for kind, term in values.items():
        key = "judge." + kind
        if term:
            lines.append(f"**{message(loc, key)}** · {term.value} ({term.article_minimum}–{term.article_maximum})")
            panel.button("judge.clear_" + kind, partial(sentence_editor, case_id=case_id, reason=reason,
                         article=article, commit=commit, **(values | {kind: None})), row=3)
        if article:
            panel.form(key, partial(edit, kind=kind), case_id,
                       Field("judge.value", 3, number=True, default=str(term.value) if term else None),
                       Field("judge.min", 19, number=True, default=str(term.article_minimum) if term else None),
                       Field("judge.max", 19, number=True, default=str(term.article_maximum) if term else None))
    if not article or fine or custody:
        if not article:
            lines.append(message(loc, "judge.none"))
        args = [n for t in (fine, custody) for n in
                ((t.value, t.article_minimum, t.article_maximum) if t else (None, None, None))]

        async def submit(request):
            await commit(request, case_id, reason, article or None, *args)

        panel.confirm("judge.review", "\n".join(lines), submit)
    else:
        lines.append(message(loc, "judge.choose"))

    async def correct(request):
        await request.response.send_modal(Form(request, message(request.locale, "judge.edit"), (
            Field("ui.public_reason", ACT_DECISION_REASON_MAX_LENGTH, paragraph=True, default=reason),
            Field("judge.article", ARTICLE_MAX_LENGTH, required=False, default=article or None),
        ), partial(sentence_start, case_id=case_id, commit=commit, fine=fine, custody=custody)))

    panel.button("judge.edit", correct, row=3)
    await private_panel(click, "\n".join(lines), panel)


async def sentence_start(request, reason, article, *, case_id, commit, fine=None, custody=None):
    await sentence_editor(request, case_id, reason, article, commit=commit,
                          fine=fine if article else None, custody=custody if article else None)
