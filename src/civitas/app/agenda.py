"""Read-only personal agenda. Entries are links, never authority to perform a write."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from civitas.domain.citizens import Citizen, CitizenStatus
from civitas.domain.government import Election, ElectionStatus, OfficeKind, OfficeTerm

from .admin_operators import AdminOperatorPolicy
from .city import Site
from .districts import DistrictRules, DistrictView
from .citizens import AccessDeniedReason, CitizenshipAccessError, is_discord_id
from .court import CourtNomination
from .prosecutor import ProsecutorMotion


@dataclass(frozen=True, slots=True)
class Notice:
    kind: str
    reference: int
    at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Diagnostics:
    read_only: bool
    commissioners: int
    reviewers: int
    arbiters: int
    disputes: int
    overdue_jobs: int
    appeals: int
    open_cases: int = 0
    judge_appointed: bool = False
    pending: tuple[Notice, ...] = ()


@dataclass(frozen=True, slots=True)
class Mandate:
    office: str
    starts_at: datetime
    ends_at: datetime
    as_of: datetime

    @property
    def elapsed_percent(self) -> int:
        duration = self.ends_at - self.starts_at
        elapsed = self.as_of - self.starts_at
        return max(0, min(100, elapsed * 100 // duration)) if self.ends_at > self.starts_at else 0


@dataclass(frozen=True, slots=True)
class Agenda:
    registered: bool = False
    offices: tuple[str, ...] = ()
    items: tuple[Notice, ...] = ()
    diagnostics: Diagnostics | None = None
    voting: tuple[tuple[OfficeKind, datetime], ...] = ()
    mandates: tuple[Mandate, ...] = ()
    sites: tuple[Site, ...] = ()
    districts: DistrictView = DistrictView()
    poll_links: tuple[tuple[OfficeKind, str], ...] = ()
    access_revoked: bool = False


class AgendaRepository(Protocol):
    async def districts(self, actor: Citizen, senator: bool, rules: DistrictRules) -> tuple[DistrictView, list]: ...
    async def public_sites(self, guild_id: int) -> tuple[Site, ...]: ...
    async def is_allowed(self, guild_id: int, user_id: int) -> bool: ...
    async def get_profile(self, guild_id: int, user_id: int) -> Citizen | None: ...
    async def list_offices(self, guild_id: int, at: datetime) -> tuple[OfficeTerm, ...]: ...
    async def get_active_court_nomination(self, discord_guild_id: int, at: datetime) -> CourtNomination | None: ...
    async def get_active_prosecutor(self, discord_guild_id: int) -> ProsecutorMotion | None: ...
    async def list_unfinished_elections(self, guild_id: int) -> tuple[Election, ...]: ...
    async def get_election(self, guild_id: int, election_id: int) -> Election | None: ...
    async def assignments(self, actor: Citizen, now: datetime, offices: set[str]) -> list[Notice]: ...
    async def signatures(self, actor: Citizen, now: datetime, incumbent: CourtNomination | None,
                         prosecutor: ProsecutorMotion | None) -> list[Notice]: ...
    async def court_notices(self, discord_guild_id: int, actor: Citizen, offices: set[str], now: datetime,
                            judge: CourtNomination | None, prosecutor: ProsecutorMotion | None) -> list[Notice]: ...
    async def diagnostics(self, guild_id: int, now: datetime, commissioners: frozenset[int],
                          reviewers: frozenset[int], arbiters: frozenset[int]) -> Diagnostics: ...


class AgendaService:
    def __init__(
        self, unit_of_work: Callable[[], AbstractAsyncContextManager[AgendaRepository]], *, guild_id: int,
        commissioners: frozenset[int], reviewers: frozenset[int], arbiters: frozenset[int],
        operators: frozenset[int], government_enabled: bool, clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        district_rules: DistrictRules = DistrictRules(),
    ) -> None:
        self._uow = unit_of_work
        self._guild_id = guild_id
        self._commissioners = commissioners
        self._reviewers = reviewers
        self._arbiters = arbiters
        self._operators = AdminOperatorPolicy(discord_guild_id=guild_id, operator_user_ids=operators)
        self._government = government_enabled
        self._district_rules = district_rules
        self._clock = clock

    async def load(self, guild_id: int | None, user_id: int) -> Agenda:
        if not is_discord_id(guild_id) or guild_id != self._guild_id:
            raise CitizenshipAccessError(AccessDeniedReason.WRONG_GUILD)
        if not is_discord_id(user_id):
            raise CitizenshipAccessError(AccessDeniedReason.NOT_ALLOWED)
        now = self._clock()
        async with self._uow() as repo:
            diagnostics = None
            if self._operators.allows(guild_id, user_id):
                diagnostics = await repo.diagnostics(guild_id, now, self._commissioners, self._reviewers, self._arbiters)
            if not await repo.is_allowed(guild_id, user_id):
                return Agenda(diagnostics=diagnostics, access_revoked=True)
            actor = await repo.get_profile(guild_id, user_id)
            if actor is None or actor.status != CitizenStatus.VERIFIED:
                return Agenda(diagnostics=diagnostics)

            offices = set()
            if user_id in self._arbiters:
                offices.add("arbiter")
            if user_id in self._reviewers:
                offices.add("reviewer")
            items = []
            voting = []
            links = []
            mandates = []
            if self._government:
                for term in await repo.list_offices(actor.guild_id, now):
                    if term.holder_citizen_id == actor.id:
                        role = "president" if term.office == OfficeKind.PRESIDENT else "senator"
                        offices.add(role)
                        mandates.append(Mandate(role, term.starts_at, term.ends_at, now))
                judge = await repo.get_active_court_nomination(guild_id, now)
                if judge and judge.candidate_citizen_id == actor.id:
                    offices.add("judge")
                    if judge.starts_at and judge.ends_at:
                        mandates.append(Mandate("judge", judge.starts_at, judge.ends_at, now))
                prosecutor = await repo.get_active_prosecutor(guild_id)
                if prosecutor and prosecutor.subject_citizen_id == actor.id:
                    offices.add("prosecutor")
                if "senator" in offices:
                    items.extend(await repo.signatures(actor, now, judge, prosecutor))
                if user_id in self._commissioners:
                    offices.add("commission")
                for vote in await repo.list_unfinished_elections(actor.guild_id):
                    active = vote.status in (ElectionStatus.OPEN, ElectionStatus.EXTENDED)
                    closes = vote.extended_until or vote.closes_at
                    if active and closes > now and actor.id in vote.eligible_citizen_ids:
                        voting.append((vote.office, closes))
                        if vote.ballot_url:
                            links.append((vote.office, vote.ballot_url))
                    if "commission" in offices and actor.id not in vote.candidate_citizen_ids:
                        if active:
                            items.append(Notice("election", vote.id, closes))
                        else:
                            detail = await repo.get_election(actor.guild_id, vote.id)
                            if not detail or detail.certified_at or detail.is_cancelled:
                                continue
                            if detail.cancellation and detail.cancellation.proposed_by_citizen_id != actor.id:
                                items.append(Notice("cancel_vote", vote.id))
                            elif detail.protocol and detail.protocol.recorded_by_citizen_id != actor.id:
                                items.append(Notice("protocol", vote.id))
                items.extend(await repo.court_notices(guild_id, actor, offices, now, judge, prosecutor))
            items.extend(await repo.assignments(actor, now, offices))
            districts, pending = await repo.districts(actor, "senator" in offices, self._district_rules)
            items.extend(Notice(kind, number) for kind, number in pending)
            items.sort(key=lambda n: (n.at is None, n.at or now, n.kind, n.reference))
            return Agenda(True, tuple(sorted(offices)), tuple(items), diagnostics, tuple(voting), tuple(mandates),
                          await repo.public_sites(actor.guild_id), districts, tuple(links))
