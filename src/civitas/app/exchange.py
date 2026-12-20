"""External orders and private employment share eligibility, never their source of funds."""

import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from civitas.domain.citizens import CitizenStatus
from civitas.domain.ledger import AccountKind, LedgerError, LedgerErrorReason, TransactionKind

from .rewards import IMPORTS, PRIZES, drop_rate, prize, progress_change
from .admin_operators import AdminOperatorPolicy
from .dice import DiceError, DiceRules, Energy, TEMPLATES, required, wins

DAY = timedelta(days=1)
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Result:
    face: int
    mods: dict[str, int]
    passed: bool
    won: bool
    personal: int
    business: int
    personal_progress: int
    business_progress: int


def settlement(task, face, mods, won, available, progress=(0, 0)):
    role = TEMPLATES[task.code].audience
    passed = wins(face, sum(mods.values()), task.target)
    # Eight ticks per unit express both quarters and the employee's half exactly.
    if won:
        ticks = task.reward * (10 if face == 20 else 6 if face == 1 else 8)
    else:
        ticks = -2 * task.reward if face == 1 else 0
    personal = business = 0
    if role == "owner":
        business = ticks
    elif role == "staff":
        personal = ticks // 2
        business = max(0, ticks // 2)
    else:
        personal = ticks
    income, saved = progress_change(progress[0], personal, available)
    firm, retained = progress_change(progress[1], business, available)
    return Result(face, mods, passed, won, income, firm, saved, retained)


@dataclass(frozen=True)
class Board:
    energy: Energy
    orders: tuple
    bonuses: dict
    actor: int
    last: object | None


class ExchangeService:
    def __init__(self, uow, *, guild_id, operators, rules=DiceRules(), offset=3,
                 clock=lambda: datetime.now(UTC), die=lambda: secrets.randbelow(20)+1, draw=lambda: secrets.randbelow(100),
                 catalog=None):
        self.uow = uow
        self.draw = draw
        self.catalog = IMPORTS if catalog is None else catalog
        self.guild = guild_id
        self.policy = AdminOperatorPolicy(discord_guild_id=guild_id, operator_user_ids=operators)
        self.rules, self.offset, self.clock, self.die = rules, offset, clock, die

    def _scope(self, guild, key="read"):
        if guild != self.guild or not isinstance(key, str) or not 1 <= len(key) <= 80:
            raise DiceError("denied")

    async def _actor(self, repo, user):
        if type(user) is not int or not 0 < user < 2**64 or not await repo.admitted(self.guild, user):
            raise DiceError("denied")
        citizens = await repo.get_citizens(self.guild, (user,), lock=True)
        if not citizens or citizens[0].status != CitizenStatus.VERIFIED:
            raise DiceError("denied")
        return citizens[0]

    async def _publish(self, repo, guild, code, tier, now, expiry, key):
        group = TEMPLATES[code].audience == "group"
        size = (2, 4, 4, 3)[tier] if group else 1
        rule = ("half", "half", "majority", "all")[tier] if group else "all"
        target = (self.rules.group_targets if group else self.rules.targets)[tier]
        return await repo.publish(guild, code, tier, target, self.rules.rewards[tier],
                                  size, rule, now, expiry, key)

    async def _rotate(self, repo, guild, now):
        await repo.cleanup(guild, now)
        if any(d.batch.startswith("auto:") for d in await repo.orders(guild, now)):
            return
        expiry = now + timedelta(minutes=self.rules.rotation_minutes)
        rotation = secrets.token_hex(8)
        # Keep each difficulty available to beginners regardless of their profession.
        common = [code for code, spec in TEMPLATES.items() if spec.audience == "all"]
        secrets.SystemRandom().shuffle(common)
        pool = [(code, tier) for tier, code in enumerate(common[:4])]
        pool += [(code, secrets.randbelow(4)) for code in ("dock", "network", "shift", "client", "launch", "expo")]
        pool += [("baths", 3), ("airship", 1), ("band", 2), ("vault", 3)]
        for code, tier in pool:
            await self._publish(repo, guild, code, tier, now, expiry, f"auto:{rotation}:{code}")

    async def operator(self, guild, user, key, *, code=None, tier=None, member=None, everyone=False):
        self._scope(guild, key)
        if not self.policy.allows(guild, user):
            raise DiceError("denied")
        async with self.uow() as repo:
            g = await repo.lock(guild)
            now = self.clock()
            if code is not None:
                if code not in TEMPLATES or type(tier) is not int or tier not in range(4):
                    raise DiceError("invalid")
                number = await self._publish(repo, g, code, tier, now, now+timedelta(minutes=self.rules.rotation_minutes),
                                             "manual:"+key)
                if number is None:
                    return
                await repo.event_once(g, user, "publish", number, key, now)
            else:
                if everyone == (member is not None):
                    raise DiceError("invalid")
                actor = None if everyone else (await self._actor(repo, member)).id
                if await repo.event_once(g, user, "refill_all" if everyone else "refill", actor, key, now):
                    await repo.restore_energy(g, actor)

    async def history(self, guild, user, page):
        self._scope(guild)
        async with self.uow() as repo:
            actor = await self._actor(repo, user)
            return await repo.history(actor.id, page)

    async def board(self, guild, user):
        self._scope(guild)
        async with self.uow() as repo:
            g = await repo.lock(guild, writing=False)
            actor = await self._actor(repo, user)
            now = self.clock()
            await self._rotate(repo, g, now)
            worker = await repo.worker(actor, now)
            orders = tuple(d for d in await repo.orders(g, now) if worker.eligible(TEMPLATES[d.code]))
            modifiers = {d.id: worker.modifiers(TEMPLATES[d.code], now, self.offset, self.rules) for d in orders}
            return Board((await repo.energy(actor.id)).current(now), orders, modifiers, actor.id, await repo.recent(actor.id))

    async def leave(self, guild, user, order, round_no):
        self._scope(guild)
        async with self.uow() as repo:
            g = await repo.lock(guild, writing=False)
            actor = await self._actor(repo, user)
            if any(o.id == order and o.round_no == round_no and actor.id in o.waiting
                   for o in await repo.orders(g, self.clock())):
                await repo.leave(actor.id, order)

    async def play(self, guild, user, order, round_no, key, expected):
        """Only one guild transaction can fill a room, spend its charges and pay its members."""
        self._scope(guild, key)
        async with self.uow() as repo:
            g = await repo.lock(guild)
            actor = await self._actor(repo, user)
            now = self.clock()
            prior = await repo.recent(actor.id, key)
            if prior:
                if prior.order_id != order:
                    raise DiceError("stale")
                return prior
            orders = await repo.orders(g, now)
            task = next((d for d in orders if d.id == order and d.round_no == round_no), None)
            if not task:
                raise DiceError("stale")
            spec = TEMPLATES[task.code]
            await repo.require_free(g, actor.id, at=now)
            worker = await repo.worker(actor, now)
            mods = worker.modifiers(spec, now, self.offset, self.rules)
            if expected != mods:
                raise DiceError("stale")
            charge = (await repo.energy(actor.id)).spend(now)
            if not await repo.event_once(g, user, "attempt", order, key, now):
                return None
            group = [(worker, mods, charge)]
            if task.size > 1:
                if actor.id in task.waiting:
                    return None
                for cid, uid in await repo.member_ids(task.waiting):
                    try:
                        other = await self._actor(repo, uid)
                        await repo.require_free(g, other.id, at=now)
                        left = (await repo.energy(other.id)).spend(now)
                    except (DiceError, LedgerError) as error:
                        if isinstance(error, LedgerError) and error.reason != LedgerErrorReason.IN_CUSTODY:
                            raise
                        await repo.leave(cid)
                        continue
                    mate = await repo.worker(other, now)
                    group.append((mate, mate.modifiers(spec, now, self.offset, self.rules), left))
                if len(group) < task.size:
                    await repo.wait(g, order, actor.id, now)
                    return None
                await repo.close_room(order)
            rolls = [(w, m, e, self.die()) for w, m, e in group]
            won = sum(wins(face, sum(m.values()), task.target) for w, m, e, face in rolls) >= required(task.size, task.rule)
            issuer = await repo.ensure_account(g, AccountKind.ISSUER)
            personal = {w.citizen: await repo.ensure_account(g, AccountKind.PERSONAL, w.citizen) for w, _, _ in group}
            firm = worker.company if spec.audience == "owner" else worker.employer if spec.audience == "staff" else None
            business = await repo.ensure_company_account(g, firm) if firm else None
            await repo.lock_accounts([issuer.id, *(a.id for a in personal.values()), *([business.id] if business else [])])
            for w, m, energy, face in rolls:
                pid = personal[w.citizen].id
                available = await repo.get_balance(pid)
                if spec.audience == "owner":
                    available = await repo.get_balance(business.id) - await repo.reserved(firm)
                progress = await repo.progress(w.citizen, firm)
                result = settlement(task, face, m, won, max(0, available), progress)
                tx = None
                net = result.personal + result.business
                if net:
                    postings = {issuer.id: -net}
                    if result.personal:
                        postings[pid] = result.personal
                    if result.business:
                        postings[business.id] = result.business
                    kind = TransactionKind.D20_REWARD if net > 0 else TransactionKind.D20_PENALTY
                    tx = (await repo.post(g, kind, f"d20:{key}:{w.citizen}", postings,
                                          actor_citizen_id=w.citizen, reason=task.code, posted_at=now)).transaction_id
                roll = await repo.roll(g, task, result, w.citizen, firm, now, tx, key)
                rate = drop_rate(task.tier, self.rules)
                if won and rate and self.draw() < rate:
                    code = prize(task.code, task.tier)
                    await repo.deliver(g, w.citizen, firm, code, PRIZES[code], now, f"prize:{roll}",
                                       roll=roll, hours=self.rules.boost_hours)
                await repo.save_energy(g, w.citizen, energy)
                if not energy.left:
                    await repo.leave(w.citizen)
            return await repo.recent(actor.id, key)

    async def market(self, guild, user):
        self._scope(guild)
        async with self.uow() as repo:
            actor = await self._actor(repo, user)
            firm = await repo.firm(actor.id)
            return firm, await repo.active_services(actor.id, self.clock())

    async def buy(self, guild, user, code, expected, key):
        self._scope(guild, key)
        item = self.catalog.get(code)
        if not item or item != expected or type(item.price) is not int or item.price <= 0:
            raise DiceError("stale")
        async with self.uow() as repo:
            g = await repo.lock(guild)
            actor = await self._actor(repo, user)
            key = "import:" + key
            prior = await repo.external(g, key)
            if prior:
                if (prior.citizen_id, prior.item, prior.price) != (actor.id, code, item.price):
                    raise DiceError("stale")
                return prior
            now = self.clock()
            await repo.require_free(g, actor.id, at=now)
            firm = await repo.firm(actor.id) if item.corporate else None
            if item.corporate and not firm:
                raise DiceError("denied")
            if not item.kind and code in await repo.active_services(actor.id, now):
                raise DiceError("active")
            payer = (await repo.ensure_company_account(g, firm.id) if firm else
                     await repo.ensure_account(g, AccountKind.PERSONAL, actor.id))
            issuer = await repo.ensure_account(g, AccountKind.ISSUER)
            await repo.lock_accounts([payer.id, issuer.id])
            reserve = await repo.reserved(firm.id) if firm else 0
            if await repo.get_balance(payer.id) - reserve < item.price:
                raise DiceError("cash")
            tx = await repo.post(g, TransactionKind.IMPORT_PURCHASE, key,
                                 {payer.id: -item.price, issuer.id: item.price},
                                 actor_citizen_id=actor.id, reason=code, posted_at=now)
            await repo.deliver(g, actor.id, firm.id if firm else None, code, item, now, key,
                               tx=tx.transaction_id, hours=item.hours)
            return await repo.external(g, key)

    async def mention(self, guild, user, roll):
        self._scope(guild)
        async with self.uow() as repo:
            g = await repo.lock(guild)
            actor = await self._actor(repo, user)
            code = await repo.earned(actor.id, roll)
            if code not in PRIZES:
                raise DiceError("denied")
            return await repo.publish_prize(g, actor.id, roll, PRIZES[code])

    async def monitor(self, guild, user):
        self._scope(guild)
        if not self.policy.allows(guild, user):
            raise DiceError("denied")
        async with self.uow() as repo:
            g = await repo.lock(guild, writing=False)
            now = self.clock()
            return await repo.monitor(g, now - 7*DAY, now)

    async def positions(self, guild, user, post=None):
        self._scope(guild)
        async with self.uow() as repo:
            actor = await self._actor(repo, user)
            items = await repo.positions(actor.guild_id, actor.id)
            firm = await repo.firm(actor.id)
            staff = await repo.staff(post) if any(p.mine and p.id == post for p in items) else ()
            return items, firm, staff, await repo.reserved(firm.id) if firm else 0

    async def publish_job(self, guild, user, title, daily, slots, key):
        self._scope(guild, key)
        if (not isinstance(title, str) or not title.isprintable() or not 1 <= len(title.strip()) <= 48
                or type(daily) is not int or not 1 <= daily <= 1000000
                or type(slots) is not int or not 1 <= slots <= 999):
            raise DiceError("invalid")
        async with self.uow() as repo:
            g = await repo.lock(guild)
            actor = await self._actor(repo, user)
            firm = await repo.firm(actor.id)
            if not firm:
                raise DiceError("denied")
            now = self.clock()
            await repo.require_free(g, actor.id, at=now)
            if await repo.event_once(g, user, "vacancy", firm.id, key, now):
                return await repo.publish_post(g, firm.id, title.strip(), daily, slots, now, key)

    async def change_job(self, guild, user, post, key, *, close=False):
        self._scope(guild, key)
        async with self.uow() as repo:
            g = await repo.lock(guild)
            actor = await self._actor(repo, user)
            now = self.clock()
            if not await repo.event_once(g, user, "close" if close else "hire", post, key, now):
                return
            offer = next((p for p in await repo.positions(g, actor.id) if p.id == post), None)
            if not offer or not offer.recruiting or close != offer.mine:
                raise DiceError("stale")
            if close:
                return await repo.stop_post(post, now)
            await repo.require_free(g, actor.id, at=now)
            if await repo.official(g, actor.id, now):
                raise DiceError("official")
            if await repo.employed(actor.id):
                raise DiceError("employed")
            account = await repo.ensure_company_account(g, offer.company_id)
            await repo.lock_accounts([account.id])
            if await repo.get_balance(account.id) - await repo.reserved(offer.company_id) < offer.daily:
                raise DiceError("funds")
            return await repo.hire_staff(g, actor.id, post, now, key)

    async def end(self, guild, user, term_id, key):
        self._scope(guild, key)
        async with self.uow() as repo:
            g = await repo.lock(guild)
            actor = await self._actor(repo, user)
            now = self.clock()
            if not await repo.event_once(g, user, "end", term_id, key, now):
                return
            term = next((t for t in await repo.contracts(g, now) if t.id == term_id), None)
            if not term or actor.id not in (term.owner_citizen_id, term.citizen_id):
                raise DiceError("denied")
            await self._pay(repo, g, term, now, "quit" if actor.id == term.citizen_id else "dismiss")

    async def _pay(self, repo, guild, term, now, ending=None):
        until = term.mandate or now
        day = term.paid + 1
        if term.started_at + day*DAY <= until:
            company = await repo.ensure_company_account(guild, term.company_id)
            personal = await repo.ensure_account(guild, AccountKind.PERSONAL, term.citizen_id)
            await repo.lock_accounts([company.id, personal.id])
            free = await repo.get_balance(company.id) - await repo.reserved(term.company_id)
            while term.started_at + day*DAY <= until:
                payment = await repo.post(guild, TransactionKind.STAFF_SALARY, f"staff:{term.id}:{day}",
                                          {company.id: -term.daily, personal.id: term.daily},
                                          reason="company_salary", posted_at=now)
                await repo.paid_staff(guild, term.id, day, payment.transaction_id)
                free -= term.daily
                if free < 0:
                    return await repo.finish_staff(term.id, term.started_at+day*DAY, "funds")
                day += 1
        if ending or term.mandate:
            await repo.finish_staff(term.id, until, "office" if term.mandate else ending)

    async def tick(self):
        async with self.uow() as repo:
            guild = await repo.lock(self.guild, writing=False)
            now = self.clock()
            active = await repo.contracts(guild, now)
        for item in active:
            if not item.mandate and item.started_at + (item.paid+1)*DAY > now:
                continue
            try:
                async with self.uow() as repo:
                    g = await repo.lock(self.guild)
                    now = self.clock()
                    term = next((t for t in await repo.contracts(g, now) if t.id == item.id), None)
                    if term:
                        await self._pay(repo, g, term, now)
            except LedgerError as error:
                log.info("Company payroll deferred (%s)", error.reason.value)
