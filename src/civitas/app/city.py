"""The waterfront is a projection of public contracts, never a second payment system."""

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from civitas.app.admin_operators import AdminOperatorPolicy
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


class CityService:
    def __init__(self, uow, *, guild_id, operators, elected, clock=lambda: datetime.now(UTC)):
        self._uow = uow
        self._guild = guild_id
        self._operators = AdminOperatorPolicy(discord_guild_id=guild_id, operator_user_ids=operators)
        self._elected = elected
        self._clock = clock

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

    async def city(self, guild, user):
        async with self._reader(guild, user) as (repo, actor):
            records = await repo.sites(actor.guild_id)
            now = self._clock()

            async def holds(office):
                return self._elected and await repo.has_active_office(actor.guild_id, actor.id, office, now)

            return City(tuple(site for site, _ in records), await holds(OfficeKind.PRESIDENT),
                        await holds(OfficeKind.PARLIAMENT),
                        frozenset(site.contract_id for site, owner in records if owner == actor.id))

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
