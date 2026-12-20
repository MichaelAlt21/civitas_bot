"""Private, single-message controls for the external exchange and company vacancies."""
from contextlib import asynccontextmanager
from functools import partial
from decimal import Decimal

import discord
from discord import app_commands

from civitas.app.dice import TEMPLATES, DiceError, chance, required
from civitas.app.rewards import PRIZES, drop_rate, prize
from civitas.domain.ledger import LedgerError

from .controls import Actions, Field, Form, confirm_action
from .history import screen
from .localization import command_description, language_for_locale, message
from .panel import defer_reply
from .responses import send_private_lines

LEVELS = ("easy", "medium", "hard", "legend")
COLORS = (0x50BE8E, 0x578BCD, 0xAC77D8, 0xE1A534)
ICONS = ("🟢", "🔵", "🟣", "🟡")


def tr(loc, key, **params):
    return message(loc, "dice."+key, **params)


def safe(value):
    return discord.utils.escape_mentions(discord.utils.escape_markdown(value, ignore_links=False))


def title(loc, code):
    return getattr(TEMPLATES[code], language_for_locale(loc))


def payouts(loc, personal, business, symbol):
    lines = []
    for key, net in (("pay", personal), ("business", business)):
        if net:
            lines.append(tr(loc, key, amount=f"{net:+} {symbol}"))
    return " · ".join(lines)


def ticks(n, symbol):
    whole, remainder = divmod(n, 8)
    fraction = f" {remainder}/8" if remainder else ""
    return f"{whole or ''}{fraction} {symbol}".strip() if n else f"0 {symbol}"


def monitor_lines(loc, data, symbol):
    def money(value):
        return f"{value:.2f} {symbol}" if value is not None else "—"

    growth = f"{(data.supply-data.opening)*100/data.opening:+.1f}%" if data.opening else "—"
    yield tr(loc, "monitor_head", total=f"{data.supply} {symbol}", growth=growth,
             issued=data.issued, removed=data.removed, imports=data.imports)
    yield tr(loc, "band")
    yield tr(loc, "balances", n=data.citizens, mean=money(data.mean), median=money(data.median))
    yield tr(loc, "activity", n=data.attempts, players=data.active,
             avg=f"{Decimal(data.attempts)/data.active:.1f}" if data.active else "—",
             net=money(data.net), items=data.trophies, wages=money(data.wages))
    for i, level in enumerate(LEVELS):
        count, wins, net = (data.categories or {}).get(str(i), (0, 0, 0))
        heading = f"{ICONS[i]} {tr(loc, level)} · "
        yield heading + tr(loc, "tier_stats", wins=wins, rolls=count,
                             amount=money(Decimal(net)/count) if count else "—")
    yield (tr(loc, "prices", change=f"{data.price_change:+.1f}%", n=data.pairs)
           if data.pairs else tr(loc, "no_pairs"))


def receipt(loc, row, symbol):
    score = sum(row.bonuses.values())
    label = tr(loc, "success" if row.won else "failed")
    if row.face in (1, 20):
        label += " · " + tr(loc, "critical" if row.face == 20 else "fumble")
    group = tr(loc, "score", count=row.successes, size=row.size) if row.size > 1 else ""
    progress = " · ".join(f"{tr(loc, key)} {value}/8" for key, value in (
        ("personal", getattr(row, "personal_progress", 0)), ("company", getattr(row, "business_progress", 0))
    ) if value)
    item = PRIZES.get(getattr(row, "item", None))
    return "\n".join(filter(None, [
        f"**{title(loc, row.code)}** · {discord.utils.format_dt(row.rolled_at, 'R')}",
        f"{label}\n🎲 {row.face} {score:+} = **{row.face+score}** / {row.target}",
        group, payouts(loc, row.personal, row.business, symbol),
        tr(loc, "points", symbol=symbol, progress=progress) if progress else "",
        tr(loc, "prize", name=getattr(item, language_for_locale(loc)), id=row.asset_id,
           until=discord.utils.format_dt(row.boost_until, "f")) if item else "",
    ]))


def energy_line(loc, energy):
    s = tr(loc, "energy", n=energy.left)
    if energy.next_at:
        s += " · " + tr(loc, "next", date=discord.utils.format_dt(energy.next_at, "R"))
    return s


def add_exchange(jobs, admin, service, symbol, *, companies):
    @asynccontextmanager
    async def respond(click, *, staff=False):
        await defer_reply(click)
        try:
            yield
            return
        except DiceError as error:
            key = "dice.error." + str(error)
        except LedgerError as error:
            code = error.reason.value
            key = "wallet.error."+code if code in ("in_custody", "insufficient_funds", "economy_read_only") else "error.temporary"
        view = Actions(click)
        view.button("ui.refresh", vacancies if staff else board)
        await send_private_lines(click, message(click.locale, key), view=view)

    @jobs.command(name="quick", description=command_description("jobs.quick"))
    async def quick(interaction: discord.Interaction):
        await board(interaction)

    @screen
    async def board(click, page=1, focus=None):
        async with respond(click):
            data = await service.board(click.guild_id, click.user.id)
            loc, view = click.locale, Actions(click)
            lines = [energy_line(loc, data.energy)]
            if data.last:
                lines.append(f"**{tr(loc, 'last')}**\n" + receipt(loc, data.last, symbol))
            ordered = sorted(data.orders, key=lambda d: (data.actor not in d.waiting, not d.waiting,
                                                         not d.batch.startswith("manual:"), d.tier))
            specialized = [d for d in ordered if TEMPLATES[d.code].audience in ("owner","staff","profession")]
            if focus == "group":
                ordered = [d for d in ordered if d.size > 1]
            elif focus == "special" and specialized:
                ordered = specialized
            if focus:
                view.button("dice.title", board, row=3)
            if focus != "group":
                view.button("dice.focus", partial(board, focus="group"), row=3)
            if specialized and focus != "special":
                view.button("dice.special", partial(board, focus="special"), row=3)
            page = min(page, max(1, (len(ordered)+9)//10))
            rows = ordered[(page-1)*10:page*10]
            options, descriptions = [], {}
            for d in rows:
                odds = chance(sum(data.bonuses[d.id].values()), d.target)
                role = TEMPLATES[d.code].audience
                marker = " 🏆" if drop_rate(d.tier, service.rules) else ""
                name = f"{ICONS[d.tier]} {title(loc, d.code)}{marker}"
                party = f" {len(d.waiting)}/{d.size}" if d.size > 1 else ""
                if d.waiting:
                    party += " · " + tr(loc, "rooms", left=d.size-len(d.waiting))
                tag = "⏳ " if data.actor in d.waiting else ""
                desc = f"{tr(loc, role)}{party} · {odds}% · {d.reward} {symbol}"
                lines.append(f"{tag}{name} · {desc}")
                options.append((d.id, tag+name))
                descriptions[d.id] = desc
            view.select("dice.pick", options, inspect_order, descriptions=descriptions)
            view.pages(partial(board, focus=focus), page, len(ordered) > page*10)
            view.button("ui.refresh", partial(board, page=page, focus=focus))
            view.button("dice.history", history)
            view.button("dice.shop", shop, row=3)
            collection_button(click, view)
            if data.last:
                share_button(view, loc, data.last)
            if rows:
                lines.append(tr(loc, "until", date=discord.utils.format_dt(min(d.expires_at for d in rows), "R")))
            await send_private_lines(click, *lines, view=view, title=tr(loc, "title"))

    def collection_button(click, view):
        client = getattr(click, "client", None)
        if client:
            assets = client.tree.get_command("assets", guild=discord.Object(id=click.guild_id))
            homes = assets.get_command("homes") if assets else None
            if homes and (open_collection := homes.extras.get("collection")):
                view.button("home.collection", open_collection, row=3)

    def share_button(view, loc, row):
        if not getattr(row, "item", None):
            return

        async def publish(click):
            async with respond(click):
                n = await service.mention(click.guild_id, click.user.id, row.id)
                panel = Actions(click)
                panel.button("dice.title", board)
                await send_private_lines(click, tr(loc, "shared", n=n) if n else tr(loc, "duplicate"), view=panel)

        name = getattr(PRIZES[row.item], language_for_locale(loc))
        view.confirm("dice.share", tr(loc, "share_prompt", name=name), publish)

    @screen
    async def shop(click):
        async with respond(click):
            loc, view = click.locale, Actions(click)
            firm, active = await service.market(click.guild_id, click.user.id)
            catalog = [(code, item) for code, item in service.catalog.items() if firm or not item.corporate]
            options, descriptions, lines = [], {}, [tr(loc, "shop_hint")]
            for i, (code, item) in enumerate(catalog):
                name = getattr(item, language_for_locale(loc))
                payer = tr(loc, "shop_firm" if item.corporate else "shop_self")
                info = f"{item.price} {symbol} · {payer}"
                if item.hours:
                    info += " · " + tr(loc, "shop_time", n=item.hours)
                if code in active:
                    until = discord.utils.format_dt(active[code], "R") if active[code] else tr(loc, "shop_forever")
                    lines.append(f"✅ **{name}** · {until}")
                else:
                    lines.append(f"**{name}** · {info}")
                    options.append((i, name))
                    descriptions[i] = info

            async def preview(request, index):
                code, item = catalog[index]

                async def pay(commit):
                    async with respond(commit):
                        order = await service.buy(commit.guild_id, commit.user.id, code, item, str(request.id))
                        panel = Actions(commit)
                        panel.button("dice.shop", shop)
                        collection_button(commit, panel)
                        panel.button("dice.title", board)
                        proof = f"#{order.asset_id}" if order.asset_id else (
                            discord.utils.format_dt(order.expires_at, "f") if order.expires_at else tr(loc, "shop_forever"))
                        await send_private_lines(commit, f"✅ {tr(loc, 'shop_ok')} · {proof}",
                                                 f"{name} · −{item.price} {symbol}", view=panel)

                name = getattr(item, language_for_locale(loc))
                detail = "shop_hint" if item.kind else ("shop_"+code if code in ("ad","party") else "shop_tower")
                prompt = f"**{name}** · {descriptions[index]}\n{tr(loc, detail)}"
                if item.corporate:
                    prompt += f"\n🏢 {safe(firm.name)}"
                await confirm_action(request, prompt, pay)

            view.select("dice.shop_pick", options, preview, descriptions=descriptions)
            collection_button(click, view)
            view.button("dice.title", board)
            await send_private_lines(click, *lines, title=tr(loc, "shop"), view=view)

    @screen
    async def history(click, page=1):
        async with respond(click):
            rows = await service.history(click.guild_id, click.user.id, page)
            view = Actions(click)
            view.pages(history, page, len(rows) == 6)
            view.button("dice.title", board)
            lines = [receipt(click.locale, row, symbol) for row in rows]
            prizes = {row.id: row for row in rows if row.item}

            async def display(request, number):
                await defer_reply(request)
                panel = Actions(request)
                share_button(panel, request.locale, prizes[number])
                panel.button("dice.history", partial(history, page=page))
                await send_private_lines(request, receipt(request.locale, prizes[number], symbol), view=panel)
            view.select("dice.souvenir", ((i, f"#{row.asset_id} · {title(click.locale, row.code)}")
                                          for i, row in prizes.items()), display)
            await send_private_lines(click, *(lines or [message(click.locale, "desk.empty")]),
                                     view=view, title=tr(click.locale, "history"))

    @screen
    async def inspect_order(click, number):
        async with respond(click):
            await show_order(click, number)

    async def show_order(click, number, result=None):
        data = await service.board(click.guild_id, click.user.id)
        loc, view = click.locale, Actions(click)
        d = next((o for o in data.orders if o.id == number), None)
        lines = [energy_line(loc, data.energy)]
        if result or (data.last and data.last.order_id == number):
            lines.append(receipt(loc, result or data.last, symbol))
            share_button(view, loc, result or data.last)
            if getattr(result or data.last, "item", None):
                collection_button(click, view)
        if not d:
            view.button("dice.title", board)
            await send_private_lines(click, *lines, tr(loc, "error.stale"), view=view)
            return
        spec, mods = TEMPLATES[d.code], data.bonuses[number]
        name = f"{ICONS[d.tier]} {title(loc, d.code)} · {tr(loc, LEVELS[d.tier])}"
        lines.append(getattr(spec, "info_"+language_for_locale(loc)))
        lines.append(tr(loc, "odds", target=d.target, chance=chance(sum(mods.values()), d.target)))
        changes = [(message(loc, k) if k.startswith("weather.") else tr(loc, k))+f" {v:+}" for k,v in mods.items()]
        lines.append(" · ".join(changes))
        if spec.audience == "staff":
            lines.append(" · ".join(tr(loc, k, amount=ticks(d.reward*4, symbol)) for k in ("pay", "business")))
        else:
            lines.append(tr(loc, "business" if spec.audience == "owner" else "pay", amount=f"{d.reward} {symbol}"))
        if spec.audience in ("owner", "staff"):
            lines.append(tr(loc, "risk" if spec.audience == "owner" else "split"))
        fine = d.reward * (1 if spec.audience == "staff" else 2)
        lines.append(tr(loc, "crit", amount=ticks(fine, symbol), symbol=symbol))
        if rate := drop_rate(d.tier, service.rules):
            item = PRIZES[prize(d.code, d.tier)]
            lines.append(tr(loc, "chance", name=getattr(item, language_for_locale(loc)), pct=rate,
                            role=tr(loc, spec.audience), hours=service.rules.boost_hours))
        if d.size > 1:
            lines.append(tr(loc, "party", count=len(d.waiting), size=d.size, need=required(d.size, d.rule)))
        lines.append(tr(loc, "expires", date=discord.utils.format_dt(d.expires_at, "R")))
        # A single rendered button owns one attempt, including duplicate deliveries.
        key = str(click.id)

        async def attempt(request):
            async with respond(request):
                result = await service.play(request.guild_id, request.user.id, number, d.round_no, key, mods)
                await show_order(request, number, result)

        async def leave(request):
            async with respond(request):
                await service.leave(request.guild_id, request.user.id, number, d.round_no)
                await show_order(request, number)

        if data.actor in d.waiting:
            lines.append(tr(loc, "wait"))
            view.button("dice.leave", leave)
        elif data.energy.left:
            view.button("dice.join" if d.size > 1 else "dice.roll", attempt, style=discord.ButtonStyle.success)
        view.button("ui.refresh", partial(inspect_order, number=number))
        view.button("dice.title", board)
        await send_private_lines(click, *lines, title=name, view=view, color=COLORS[d.tier])

    @screen
    async def vacancies(click, page=1):
        async with respond(click, staff=True):
            await show_jobs(click, page)

    async def show_jobs(click, page=1, notice=None):
        items, firm, _, reserve = await service.positions(click.guild_id, click.user.id)
        view, loc = Actions(click), click.locale
        lines = [tr(loc, notice)] if notice else []
        if firm:
            lines.append(tr(loc, "reserve", name=safe(firm.name), amount=f"{reserve} {symbol}"))
            view.button("dice.post", new_job, style=discord.ButtonStyle.primary)
        page = min(page, max(1, (len(items)+7)//8))
        rows = items[(page-1)*8:page*8]
        lines.append(tr(loc, "job_rules"))
        options = []
        for job in rows:
            tag = tr(loc, "mine") if job.mine else tr(loc, "my_job") if job.current_id else ""
            lines.append(f"**{safe(job.name)}** {tag}\n{job_line(loc, job)}")
            options.append((job.id, f"{job.title} · {job.name}"))
        if not rows:
            lines.append(tr(loc, "none"))
        view.select("dice.vacancy", options, job_card)
        view.pages(vacancies, page, len(items)>page*8)
        view.button("ui.refresh", partial(vacancies, page=page))
        view.button("dice.title", board)
        await send_private_lines(click, *lines, title=tr(loc, "firms"), view=view)

    def job_line(loc, job):
        return tr(loc, "job_line", title=safe(job.title), used=job.filled, slots=job.slots,
                  amount=f"{job.daily} {symbol}")

    async def new_job(click):
        async def submit(request, title, daily, slots):
            async def save(commit):
                async with respond(commit, staff=True):
                    await service.publish_job(commit.guild_id, commit.user.id, title, daily, slots, str(request.id))
                    await show_jobs(commit, notice="posted")
            prompt = tr(request.locale, "job_line", title=safe(title), used=0, slots=slots, amount=f"{daily} {symbol}")
            await confirm_action(request, prompt+"\n"+tr(request.locale, "job_rules"), save)
        fields = (Field("dice.job", 48), Field("dice.salary", 7, number=True), Field("dice.slots", 3, number=True))
        await click.response.send_modal(Form(click, tr(click.locale, "create"), fields, submit))

    @screen
    async def job_card(click, number, page=1):
        async with respond(click, staff=True):
            items, firm, staff, reserve = await service.positions(click.guild_id, click.user.id, number)
            job = next((p for p in items if p.id == number), None)
            if not job:
                raise DiceError("stale")
            loc, view = click.locale, Actions(click)
            lines = [job_line(loc, job), tr(loc, "job_rules")]

            async def commit(request, term=None):
                async with respond(request, staff=True):
                    if term is not None:
                        await service.end(request.guild_id, request.user.id, term, str(click.id))
                    else:
                        await service.change_job(request.guild_id, request.user.id, number, str(click.id), close=job.mine)
                    await show_jobs(request, notice="saved")

            if job.mine:
                lines.append(tr(loc, "reserve", name=safe(firm.name), amount=f"{reserve} {symbol}"))
                if job.recruiting:
                    view.confirm("dice.stop", tr(loc, "stop")+" · "+job_line(loc, job), commit)
                else:
                    lines.append(tr(loc, "closed"))
                members = staff[(page-1)*15:page*15]
                users = {t.id:int(t.discord_user_id) for t in members}
                lines.extend(f"#{i} · <@{uid}>" for i,uid in users.items())

                async def dismiss(request, term):
                    prompt = f"<@{users[term]}> · {safe(job.title)}\n{tr(loc, 'remove')}"
                    await confirm_action(request, prompt, partial(commit, term=term))
                view.select("dice.dismiss", ((i, f"#{i} · {uid}") for i,uid in users.items()), dismiss)
                view.pages(partial(job_card, number=number), page, len(staff) > page*15)
            elif job.current_id:
                view.confirm("dice.quit", tr(loc, "remove"), partial(commit, term=job.current_id))
            else:
                view.confirm("dice.applicant", safe(job.name)+"\n"+"\n".join(lines), commit)
            view.button("dice.firms", vacancies)
            await send_private_lines(click, *lines, title=safe(job.name), view=view)

    if companies:
        @jobs.command(name="firms", description=command_description("jobs.firms"))
        async def firms(interaction: discord.Interaction):
            await vacancies(interaction)

    if admin is None:
        return

    @screen
    async def monitor(click):
        async with respond(click):
            stats = await service.monitor(click.guild_id, click.user.id)
            view = Actions(click)
            view.button("ui.refresh", monitor)
            view.button("dice.admin", manage.callback)
            await send_private_lines(click, *monitor_lines(click.locale, stats, symbol),
                                     title=tr(click.locale, "monitor"), view=view)

    @admin.command(name="exchange", description=command_description("admin.exchange"))
    @screen
    async def manage(interaction: discord.Interaction):
        async with respond(interaction):
            loc, view = interaction.locale, Actions(interaction)
            if not service.policy.allows(interaction.guild_id, interaction.user.id):
                raise DiceError("denied")
            codes = tuple(TEMPLATES)

            async def generate(click, index):
                code = codes[index]
                picker = Actions(click)

                async def difficulty(request, tier):
                    async def publish(commit):
                        async with respond(commit):
                            await service.operator(commit.guild_id, commit.user.id, str(request.id), code=code, tier=tier)
                            await done(commit, "published")
                    prompt = f"{title(loc, code)} · {tr(loc, LEVELS[tier])} · {service.rules.rewards[tier]} {symbol}"
                    await confirm_action(request, prompt, publish)
                picker.select("dice.level", ((i, tr(loc, label)) for i,label in enumerate(LEVELS)), difficulty)
                await defer_reply(click)
                await send_private_lines(click, title(loc, code), tr(loc, "level"), view=picker)

            async def done(request, key):
                view = Actions(request)
                view.button("dice.admin", manage.callback)
                await send_private_lines(request, tr(loc, key), view=view)

            async def reset(click, member=None):
                async def restore(request):
                    async with respond(request):
                        await service.operator(request.guild_id, request.user.id, str(click.id),
                                               member=member, everyone=member is None)
                        await done(request, "refilled")
                label = tr(loc, "reset_all") if member is None else f"{tr(loc, 'reset')} · <@{member}>"
                await confirm_action(click, label+"?", restore)

            view.select("dice.template", ((i, title(loc, code)+" · "+tr(loc, TEMPLATES[code].audience))
                                          for i,code in enumerate(codes)), generate)
            users = discord.ui.UserSelect(placeholder=tr(loc, "select_user"), row=3)

            async def select_user(click):
                await reset(click, users.values[0].id)
            users.callback = select_user
            view.add_item(users)
            view.button("dice.monitor", monitor, style=discord.ButtonStyle.primary)
            view.button("dice.reset_all", reset, style=discord.ButtonStyle.danger)
            view.button("dice.title", board)
            await send_private_lines(interaction, tr(loc, "template"), tr(loc, "select_user"),
                                     title=tr(loc, "admin"), view=view)
