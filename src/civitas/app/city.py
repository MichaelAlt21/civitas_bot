"""The waterfront is a projection of public contracts, never a second payment system."""

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from civitas.app.admin_operators import AdminOperatorPolicy
from civitas.app.chronicle import Chronicle, panorama, project_history
from civitas.app.districts import DistrictRules, DistrictService
from civitas.app.seasons import DEFAULT_HOLIDAYS
from civitas.app.citizens import is_discord_id
from civitas.domain.citizens import CitizenStatus
from civitas.domain.government import OfficeKind
from civitas.domain.treasury import ContractStatus, Project


class Section(StrEnum):
    NEWS = "news"
    OPINION = "opinion"
    SATIRE = "satire"
    INTERVIEW = "interview"


@dataclass(frozen=True, slots=True)
class Site:
    project: Project
    status: ContractStatus
    contract_id: int
    amount: int
    opened: datetime | None


@dataclass(frozen=True, slots=True)
class City:
    sites: tuple[Site, ...]
    president: bool
    senator: bool
    own_contracts: frozenset[int]


@dataclass(frozen=True, slots=True)
class Draft:
    category: Section
    headline: str
    body: str
    project: Project | None = None

    def validate(self):
        if (not isinstance(self.category, Section)
                or self.project is not None and not isinstance(self.project, Project)
                or not 1 <= len(self.headline) <= 80 or not self.headline.strip()
                or not self.headline.isprintable() or not self.body.strip()
                or len(self.body) > 1200 or "\x00" in self.body):
            raise CityError("invalid")


@dataclass(frozen=True, slots=True)
class Article:
    id: int
    author: int
    published_at: datetime
    draft: Draft


class CityError(Exception):
    pass


PAGE_SIZE = 5
DEFAULT_CAPSULE_TERMS = (1, 2, 3)


class CityService:
    def __init__(self, uow, *, guild_id, operators, elected, clock=lambda: datetime.now(UTC),
                 government_enabled=None, district_rules=DistrictRules(), capsule_terms=DEFAULT_CAPSULE_TERMS):
        self._uow = uow
        self._guild = guild_id
        self._operators = AdminOperatorPolicy(discord_guild_id=guild_id, operator_user_ids=operators)
        self._elected = elected
        self._clock = clock
        self._district_rules = district_rules
        self.capsule_terms = capsule_terms
        self.districts = DistrictService(self._reader, clock, elected if government_enabled is None
                                         else government_enabled, district_rules)

    @asynccontextmanager
    async def _reader(self, guild, user, *, write=False):
        if guild != self._guild or not is_discord_id(user):
            raise CityError("denied")
        async with self._uow() as repo:
            if not await repo.is_allowed(guild, user):
                raise CityError("denied")
            people = await repo.get_citizens(guild, (user,), lock=write)
            if not people or people[0].status != CitizenStatus.VERIFIED:
                raise CityError("denied")
            yield repo, people[0]

    async def calendar(self, guild, at=None):
        """Only public annual dates are exposed, including on the registration screen."""
        if guild != self._guild:
            raise CityError("denied")
        now = self._clock()
        async with self._uow() as repo:
            changes = await repo.holidays(guild, min(at, now) if at else now)
            return tuple(changes.get(h.kind, h) for h in DEFAULT_HOLIDAYS)

    async def set_holiday(self, guild, user, *, administrator, kind, revision, day):
        if guild != self._guild or not is_discord_id(user) or administrator is not True:
            raise CityError("denied")
        if (kind not in {h.kind for h in DEFAULT_HOLIDAYS} or type(revision) is not int
                or not 0 <= revision < 2**63):
            raise CityError("holiday_invalid")
        try:
            parsed = datetime.strptime(day+".2000", "%d.%m.%Y").date() if day is not None else None
        except (TypeError, ValueError):
            raise CityError("holiday_invalid") from None
        async with self._uow() as repo:
            now = self._clock()
            current = (await repo.holidays(guild, now)).get(kind)
            if (current.revision if current else 0) != revision or not await repo.change_holiday(
                    guild, user, kind, revision, parsed, now):
                raise CityError("holiday_stale")

    async def city(self, guild, user):
        async with self._reader(guild, user) as (repo, actor):
            records = await repo.sites(actor.guild_id)
            now = self._clock()

            async def holds(office):
                return self._elected and await repo.has_active_office(actor.guild_id, actor.id, office, now)

            return City(tuple(site for site, _ in records), await holds(OfficeKind.PRESIDENT),
                        await holds(OfficeKind.PARLIAMENT),
                        frozenset(site.contract_id for site, owner in records if owner == actor.id))

    async def presidencies(self, guild, user, page=1):
        if type(page) is not int or page < 1:
            raise CityError("invalid")
        async with self._reader(guild, user) as (repo, actor):
            terms = await repo.presidencies(actor.guild_id, self._clock(), offset=(page-1)*PAGE_SIZE,
                                           limit=PAGE_SIZE+1)
            return terms[:PAGE_SIZE], len(terms) > PAGE_SIZE

    async def chronicle(self, guild, user, number=None, *, all_time=False):
        if number is not None and (type(number) is not int or not 0 < number < 2**63):
            raise CityError("invalid")
        async with self._reader(guild, user) as (repo, actor):
            now = self._clock()
            g = actor.guild_id
            terms = () if all_time else await repo.presidencies(g, now, number=number)
            if number is not None and not terms:
                raise CityError("term_missing")
            term = terms[0] if terms else None
            start = term.start if term else None
            # A finished term owns [start, end). Include events at now in a live view.
            before = term.end if term and term.end <= now else now + timedelta(microseconds=1)
            projects = project_history(await repo.project_records(g, before))

            async def snapshot(cut):
                return panorama(projects, cut, await repo.district_snapshot(g, cut, self._district_rules))

            events = [e for e in projects if (not start or e.at >= start) and e.at < before]
            events.extend(await repo.district_events(g, start, before))
            events.sort(key=lambda e: e.at)
            return Chronicle(term, min(now, term.end) if term else now, await snapshot(start) if start else None,
                             await snapshot(before), tuple(events))

    async def capsules(self, guild, user, page=1):
        if type(page) is not int or page < 1:
            raise CityError("capsule_missing")
        async with self._reader(guild, user) as (repo, actor):
            items = await repo.capsules(actor.guild_id, self._clock(), offset=(page-1)*PAGE_SIZE, limit=PAGE_SIZE+1)
            return items[:PAGE_SIZE], len(items) > PAGE_SIZE

    async def capsule(self, guild, user, number):
        async with self._reader(guild, user) as (repo, actor):
            items = await repo.capsules(actor.guild_id, self._clock(), number=number)
            if not items or number is None:
                raise CityError("capsule_missing")
            return items[0]

    async def seal(self, guild, user, terms, body, key):
        if (type(terms) is not int or terms not in self.capsule_terms or not isinstance(body, str)
                or not body.strip() or len(body) > 600 or "\x00" in body or not key or len(key) > 80):
            raise CityError("capsule_invalid")
        async with self._reader(guild, user, write=True) as (repo, actor):
            number = await repo.seal(actor, terms, body, key, self._clock())
            if not number:
                raise CityError("capsule_missing")
            return number

    async def withdraw_capsule(self, guild, user, number):
        async with self._reader(guild, user, write=True) as (repo, actor):
            items = await repo.capsules(actor.guild_id, self._clock(), number=number, reveal=False)
            if not items or number is None:
                raise CityError("capsule_missing")
            if not self.can_withdraw(guild, user, items[0]):
                raise CityError("denied")
            if not await repo.withdraw_capsule(actor, number, self._clock()):
                raise CityError("capsule_missing")

    async def page(self, guild, user, page=1):
        if type(page) is not int or page < 1:
            raise CityError("invalid")
        async with self._reader(guild, user) as (repo, actor):
            items = await repo.articles(actor.guild_id, (page-1)*PAGE_SIZE, PAGE_SIZE+1)
            return items[:PAGE_SIZE], len(items) > PAGE_SIZE

    async def read(self, guild, user, number):
        async with self._reader(guild, user) as (repo, actor):
            article = await repo.article(actor.guild_id, number)
            if not article:
                raise CityError("missing")
            return article

    async def publish(self, guild, user, draft: Draft, key):
        draft.validate()
        if not key or len(key) > 80:
            raise CityError("invalid")
        async with self._reader(guild, user, write=True) as (repo, actor):
            article = await repo.publish(actor, draft, key)
            if not article or article.author != user or article.draft != draft:
                raise CityError("missing")
            return article

    def can_withdraw(self, guild, user, article):
        return article.author == user or self._operators.allows(guild, user)

    async def withdraw(self, guild, user, number):
        async with self._reader(guild, user, write=True) as (repo, actor):
            article = await repo.article(actor.guild_id, number)
            if not article:
                raise CityError("missing")
            if not self.can_withdraw(guild, user, article):
                raise CityError("denied")
            if not await repo.withdraw(actor.guild_id, user, number):
                raise CityError("missing")
