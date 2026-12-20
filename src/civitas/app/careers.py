"""Standing civic jobs, separate from one-off tasks and elected mandates."""

import logging
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta

from civitas.app.admin_operators import AdminOperatorPolicy
from civitas.app.jobs import JobsRules, budget_week
from civitas.domain.citizens import CitizenStatus
from civitas.domain.ledger import AccountKind, LedgerError, TransactionKind

log = logging.getLogger(__name__)
DAY = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Terms:
    name_ru: str
    name_en: str
    slots: int
    daily: int
    training: int = 0
    gear: int = 0

    def validate(self):
        names = (self.name_ru, self.name_en)
        if (not all(1 <= len(n) <= 48 and n.strip() == n and n.isprintable() for n in names)
                or type(self.slots) is not int or not 0 <= self.slots <= 999
                or not all(type(n) is int and 0 <= n <= 1_000_000 for n in (self.daily, self.training, self.gear))
                or self.daily == 0):
            raise CareerError("invalid")


# Proposed starting roster. Only used once per guild, editable through Discord.
DEFAULT_ROSTER = (
    Terms("Грузчик", "Dockworker", 2, 2),
    Terms("Почтальон", "Mail carrier", 2, 2),
    Terms("Архивист", "Archivist", 1, 4, 15),
    Terms("Диспетчер", "Dispatcher", 1, 5, 20, 10),
    Terms("Инженер", "Engineer", 1, 8, 40, 35),
    Terms("ИТ-специалист", "IT specialist", 1, 9, 50, 60),
)


@dataclass(frozen=True, slots=True)
class Position:
    id: int
    terms: Terms
    occupied: int
    committed: int
    qualified: bool
    active_rates: tuple[int, ...] = ()

    @property
    def free(self):
        return max(0, self.terms.slots - self.occupied)

    @property
    def price(self):
        return 0 if self.qualified else self.terms.training + self.terms.gear


@dataclass(frozen=True, slots=True)
class Employment:
    id: int
    career_id: int
    daily: int
    started_at: datetime
    paid: int

    @property
    def due(self):
        return self.started_at + (self.paid + 1)*DAY


@dataclass(frozen=True, slots=True)
class Catalog:
    revision: int
    positions: tuple[Position, ...]
    current: Employment | None
    cap: int

    def find(self, number):
        for position in self.positions:
            if position.id == number:
                return position
        raise CareerError("stale")


class CareerError(Exception):
    pass


def weekly_cost(positions):
    """Allow for replacing lower-rate employees at the new offer rate."""
    total = 0
    for p in positions:
        total += p.committed + p.free * p.terms.daily
        if p.terms.slots:
            total += sum(max(0, p.terms.daily - rate) for rate in p.active_rates)
    return 7 * total


def allocation(catalog, terms, release=None):
    """Price one additional position, optionally transferring a vacant seat."""
    terms.validate()
    if terms.slots != 1:
        raise CareerError("invalid")
    positions = list(catalog.positions)
    if any(p.terms.name_ru.casefold() == terms.name_ru.casefold()
           or p.terms.name_en.casefold() == terms.name_en.casefold() for p in positions):
        raise CareerError("duplicate")
    reduced = None
    if release is not None:
        old = catalog.find(release)
        if not old.free:
            raise CareerError("occupied")
        reduced = replace(old.terms, slots=old.terms.slots-1)
        positions[positions.index(old)] = replace(old, terms=reduced)
    cost = weekly_cost([*positions, Position(0, terms, 0, 0, False)])
    return cost, reduced


class CareerService:
    def __init__(self, unit_of_work, *, guild_id, operators, rules: JobsRules, contract_cap,
                 defaults=DEFAULT_ROSTER, clock=lambda: datetime.now(UTC)):
        self._uow = unit_of_work
        self.guild_id = guild_id
        self._policy = AdminOperatorPolicy(discord_guild_id=guild_id, operator_user_ids=operators)
        self.rules = rules
        self.contract_cap = contract_cap
        self.cap = max(0, rules.overall_weekly_limit - rules.npc_weekly_limit - contract_cap)
        self._clock = clock
        self.defaults = defaults

    def manager(self, guild_id, user_id):
        return self._policy.allows(guild_id, user_id)

    async def initialize(self):
        async with self._uow() as repo:
            guild = await repo.ensure_guild(self.guild_id)
            if await repo.start_catalog(guild):
                remaining = self.cap
                for terms in self.defaults:
                    terms.validate()
                    slots = min(terms.slots, remaining // (7 * terms.daily))
                    await repo.save(guild, None, replace(terms, slots=slots))
                    remaining -= slots * 7 * terms.daily

    async def _actor(self, repo, guild_id, user_id):
        if guild_id != self.guild_id or not await repo.admitted(guild_id, user_id):
            raise CareerError("denied")
        citizens = await repo.get_citizens(guild_id, (user_id,), lock=True)
        if not citizens or citizens[0].status != CitizenStatus.VERIFIED:
            raise CareerError("denied")
        return citizens[0]

    async def catalog(self, guild_id, user_id, *, admin=False):
        async with self._uow() as repo:
            if admin:
                if not self.manager(guild_id, user_id):
                    raise CareerError("denied")
                guild, actor = await repo.ensure_guild(guild_id), None
            else:
                citizen = await self._actor(repo, guild_id, user_id)
                guild, actor = citizen.guild_id, citizen.id
            return await repo.catalog(guild, actor, self.cap)

    async def edit(self, guild_id, user_id, revision, number, terms: Terms):
        if not self.manager(guild_id, user_id):
            raise CareerError("denied")
        terms.validate()
        async with self._uow() as repo:
            guild = await repo.ensure_guild(guild_id)
            current = await repo.catalog(guild, None, self.cap)
            if revision != current.revision:
                raise CareerError("stale")
            old = current.find(number) if number is not None else None
            if old and 0 < terms.slots < old.occupied:
                raise CareerError("occupied")
            others = [p for p in current.positions if p.id != number]
            if any(p.terms.name_ru.casefold() == terms.name_ru.casefold()
                   or p.terms.name_en.casefold() == terms.name_en.casefold() for p in others):
                raise CareerError("duplicate")
            others.append(replace(old, terms=terms) if old else Position(0, terms, 0, 0, False))
            cost = weekly_cost(others)
            if cost > self.cap and cost >= weekly_cost(current.positions) and terms.slots:
                raise CareerError("limit")
            number = await repo.save(guild, number, terms)
            await repo.event(guild, user_id, "configure", {"id": number, **asdict(terms)})

    async def allocate(self, guild_id, user_id, revision, terms, release=None):
        if not self.manager(guild_id, user_id):
            raise CareerError("denied")
        async with self._uow() as repo:
            guild = await repo.ensure_guild(guild_id)
            catalog = await repo.catalog(guild, None, self.cap)
            if catalog.revision != revision:
                raise CareerError("stale")
            cost, reduced = allocation(catalog, terms, release)
            if cost > self.cap:
                raise CareerError("limit")
            if reduced:
                await repo.save(guild, release, reduced)
                await repo.event(guild, user_id, "configure", {"id": release, **asdict(reduced)})
            number = await repo.save(guild, None, terms)
            await repo.event(guild, user_id, "configure", {"id": number, **asdict(terms)})

    async def hire(self, guild_id, user_id, position: Position, revision, request_key):
        if not request_key or len(request_key) > 80:
            raise CareerError("invalid")
        async with self._uow() as repo:
            citizen = await self._actor(repo, guild_id, user_id)
            guild = citizen.guild_id
            catalog = await repo.catalog(guild, citizen.id, self.cap)
            if await repo.replay(guild, citizen.id, position.id, request_key):
                return
            offer = catalog.find(position.id)
            if revision != catalog.revision or position.terms != offer.terms or position.price != offer.price:
                raise CareerError("stale")
            if await repo.official(guild, citizen.id, self._clock()):
                raise CareerError("official")
            if catalog.current or await repo.staff_job(citizen.id):
                raise CareerError("employed")
            if not offer.free:
                raise CareerError("full")
            if weekly_cost(catalog.positions) > self.cap:
                raise CareerError("limit")
            now = self._clock()
            await repo.require_free(guild, citizen.id, at=now)
            fee_tx = None
            if offer.price:
                personal = await repo.ensure_account(guild, AccountKind.PERSONAL, citizen.id)
                treasury = await repo.ensure_account(guild, AccountKind.TREASURY)
                fee = await repo.post(guild, TransactionKind.CAREER_FEE, "career_fee:" + request_key,
                                      {personal.id: -offer.price, treasury.id: offer.price},
                                      actor_citizen_id=citizen.id, reason="career_qualification", posted_at=now)
                fee_tx = fee.transaction_id
            await repo.hire(guild, citizen.id, offer, now, request_key, fee_tx)
            await repo.event(guild, user_id, "hire", {"career": offer.id, "fee": offer.price})

    async def quit(self, guild_id, user_id, term_id):
        async with self._uow() as repo:
            citizen = await self._actor(repo, guild_id, user_id)
            await repo.release_officials(citizen.guild_id, self._clock())
            current = (await repo.catalog(citizen.guild_id, citizen.id, self.cap)).current
            if not current or current.id != term_id:
                raise CareerError("stale")
            now = self._clock()
            await repo.finish(term_id, now)
            await repo.event(citizen.guild_id, user_id, "quit", {"term": term_id})

    async def pay_one(self, user_id):
        async with self._uow() as repo:
            citizen = await self._actor(repo, self.guild_id, user_id)
            guild = citizen.guild_id
            now = self._clock()
            await repo.release_officials(guild, now)
            term = await repo.next_due(guild, citizen.id, now)
            if not term:
                return False
            date, start, end = budget_week(now, self.rules.budget_timezone)
            period = await repo.get_or_create_budget_period(guild, start, end, now, self.rules.caps, week_start_date=date)
            if period.spent_total + period.reserved_total + term.daily > period.caps.overall:
                return False
            available = min(self.cap, period.caps.overall - period.caps.npc - self.contract_cap)
            if not await repo.spend(period.id, available, term.daily):
                return False
            treasury = await repo.ensure_account(guild, AccountKind.TREASURY)
            personal = await repo.ensure_account(guild, AccountKind.PERSONAL, citizen.id)
            day = term.paid + 1
            payout = await repo.post(guild, TransactionKind.SALARY, f"salary:{term.id}:{day}",
                                     {treasury.id: -term.daily, personal.id: term.daily},
                                     reason="daily_salary", posted_at=now)
            await repo.record_pay(guild, term.id, day, period.id, payout.transaction_id)
            return True

    async def tick(self):
        async with self._uow() as repo:
            await repo.release_officials(await repo.ensure_guild(self.guild_id), self._clock())
            due = await repo.due(self.guild_id, self._clock())
        for user_id in due:
            try:
                await self.pay_one(user_id)
            except CareerError:
                continue
            except LedgerError as exc:
                log.info("Salary deferred (%s)", exc.reason.value)
            except Exception as exc:
                log.warning("Salary deferred (%s)", type(exc).__name__)
