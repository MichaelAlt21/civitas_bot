"""Personal architecture and voluntary civic honours. Neither confers economic rights."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from civitas.app.citizens import is_discord_id
from civitas.domain.citizens import CitizenStatus
from civitas.domain.government import OfficeKind


class DistrictError(Exception):
    pass


class Facade(StrEnum):
    JADE = "jade"
    AMBER = "amber"
    SAPPHIRE = "sapphire"


@dataclass(frozen=True, slots=True)
class DistrictRules:
    # Proposed season profile: distinct customers required for each upgrade.
    client_thresholds: tuple[int, int, int] = (1, 3, 6)

    def __post_init__(self):
        a, b, c = self.client_thresholds
        if not 0 < a < b < c:
            raise ValueError("Tower thresholds must increase")

    def level(self, customers):
        return 1 + sum(customers >= limit for limit in self.client_thresholds)


@dataclass(frozen=True, slots=True)
class Tower:
    id: int
    name: str
    activity: str
    facade: Facade
    level: int
    revision: int
    # Only the owner receives the exact remaining number.
    remaining: int | None = None
    decor: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DistrictView:
    towers: tuple[tuple[Facade, int], ...] = ()
    monuments: int = 0
    decor: tuple[tuple[str, ...], ...] = ()
    sponsors: tuple[str, ...] = ()
    hosts: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class Monument:
    id: int
    proposer: int
    subject: int
    title: str
    inscription: str
    consent: datetime | None
    opened: datetime | None

    @property
    def stage(self):
        return "open" if self.opened else "review" if self.consent else "proposed"

    def actions(self, user, senator):
        if self.opened:
            return ("retire",) if self.subject == user else ()
        if user == self.subject:
            return ("decline",) if self.consent else ("consent", "decline")
        if user == self.proposer:
            return ("cancel",)
        if senator and self.consent:
            return ("approve", "reject")
        return ()

    def visible(self, user, senator):
        return bool(self.opened or self.actions(user, senator))


class DistrictService:
    def __init__(self, reader, clock, government, rules):
        self._reader = reader
        self._clock = clock
        self._government = government
        self._rules = rules

    async def towers(self, guild, user):
        async with self._reader(guild, user) as (repo, actor):
            result = []
            for row in await repo.tower_rows(actor.guild_id):
                level = self._rules.level(row.clients)
                remaining = None
                if actor.id == row.owner_citizen_id:
                    remaining = self._rules.client_thresholds[level-1] - row.clients if level < 4 else 0
                result.append(Tower(row.id, row.name, row.activity, Facade(row.facade),
                                    level, row.revision, remaining, tuple(getattr(row, "decor", ()))))
            return tuple(result)

    async def design(self, guild, user, tower, facade, key):
        if not isinstance(facade, Facade) or not key or len(key) > 80:
            raise DistrictError("invalid")
        async with self._reader(guild, user, write=True) as (repo, actor):
            record = await repo.lock_firm(actor.guild_id, tower.id)
            if not record or record.owner_citizen_id != actor.id:
                raise DistrictError("denied")
            previous = await repo.design_by_key(actor.guild_id, key)
            if previous:
                if tuple(previous) != (actor.id, tower.id, facade.value):
                    raise DistrictError("stale")
                return
            if await repo.latest_design(tower.id) != tower.revision:
                raise DistrictError("stale")
            await repo.set_design(actor, tower.id, facade, key, self._clock())

    async def _senator(self, repo, actor):
        return self._government and await repo.has_active_office(
            actor.guild_id, actor.id, OfficeKind.PARLIAMENT, self._clock())

    async def gallery(self, guild, user, *, pending=False):
        async with self._reader(guild, user) as (repo, actor):
            senator = await self._senator(repo, actor) if pending else False
            records = await repo.monuments(actor.guild_id, pending=pending)
            return tuple(item for item in records if item.visible(user, senator))

    async def plaque(self, guild, user, number):
        async with self._reader(guild, user) as (repo, actor):
            senator = await self._senator(repo, actor)
            item = await repo.monument(actor.guild_id, number)
            if not item or not item.visible(user, senator):
                raise DistrictError("missing")
            return item, item.actions(user, senator)

    async def nominate(self, guild, user, subject, title, inscription, key):
        if not self._government:
            raise DistrictError("disabled")
        if not is_discord_id(subject) or subject == user:
            raise DistrictError("subject")
        if (not key or len(key) > 80 or not 1 <= len(title) <= 48 or not title.isprintable()
                or not 1 <= len(inscription) <= 280 or not inscription.isprintable()
                or not title.strip() or not inscription.strip()):
            raise DistrictError("invalid")
        async with self._reader(guild, user) as (repo, actor):
            people = await repo.get_citizens(guild, (user, subject), lock=True)
            valid = {c.discord_user_id: c for c in people if c.status == CitizenStatus.VERIFIED}
            if user not in valid or subject not in valid or not await repo.is_allowed(guild, subject):
                raise DistrictError("subject")
            return await repo.nominate(actor, valid[subject], title, inscription, key, self._clock())

    async def decide(self, guild, user, number, action, stage):
        async with self._reader(guild, user, write=True) as (repo, actor):
            item = await repo.monument(actor.guild_id, number, lock=True)
            if not item or item.stage != stage:
                raise DistrictError("stale")
            if action not in item.actions(user, await self._senator(repo, actor)):
                raise DistrictError("denied")
            if action == "approve":
                people = await repo.get_citizens(guild, (item.subject,), lock=False)
                if (not people or people[0].status != CitizenStatus.VERIFIED
                        or not await repo.is_allowed(guild, item.subject)):
                    raise DistrictError("subject")
            await repo.decide(actor, number, action, self._clock())
