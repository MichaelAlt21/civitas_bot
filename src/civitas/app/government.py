"""Record external votes and independently certify public mandates and impeachment."""

import re
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol
from urllib.parse import SplitResult, urlsplit, urlunsplit

from civitas.app.authorization import Authorizer, as_async_authorizer
from civitas.app.citizens import AccessDeniedReason, CitizenshipAccessError, is_discord_id
from civitas.app.wallet import WalletRepository
from civitas.domain.citizens import Citizen, CitizenStatus
from civitas.domain.government import (
    CandidateTally,
    CrisisResolution,
    Election,
    ElectionCancellation,
    ElectionProtocol,
    ElectionStatus,
    Impeachment,
    OfficeKind,
    OfficeRoleAssignment,
    OfficeTerm,
)
from civitas.domain.ledger import MAX_AMOUNT, MAX_IDEMPOTENCY_KEY_LENGTH

_PUBLIC_OUTCOMES = {ElectionStatus.NO_QUORUM, ElectionStatus.TIED, ElectionStatus.APPLIED}
_CERTIFIABLE = {ElectionStatus.NO_QUORUM, ElectionStatus.TIED, ElectionStatus.PENDING_CERTIFICATION}
_VOTING = {ElectionStatus.OPEN, ElectionStatus.EXTENDED}
_BASIS_POINTS = 10_000


@dataclass(frozen=True, slots=True)
class Campaign:
    number: int
    user_id: int
    text: str


@dataclass(frozen=True, slots=True)
class CampaignBoard:
    office: OfficeKind
    previous: int
    seats: int
    entries: tuple[Campaign, ...]
    can_open: bool
    checklist: tuple[str, ...] = ()
    electorate: int = 0
    minimum: int = 0
    independent: int = 0
    quorum: int = 0


@dataclass(frozen=True, slots=True)
class Ballot:
    id: int
    office: OfficeKind
    seats: int
    quorum: int
    closes_at: datetime
    candidate_discord_user_ids: tuple[int, ...]
    url: str | None = None
    programs: tuple[Campaign, ...] = ()


class GovernmentErrorReason(StrEnum):
    CITIZEN_NOT_VERIFIED = "citizen_not_verified"
    COMMISSIONER_REQUIRED = "commissioner_required"
    INVALID_OFFICE = "invalid_office"
    CAMPAIGN_CHANGED = "campaign_changed"
    INVALID_CANDIDATES = "invalid_candidates"
    INSUFFICIENT_ELIGIBLE = "insufficient_eligible"
    INSUFFICIENT_COMMISSIONERS = "insufficient_commissioners"
    INVALID_TEXT = "invalid_text"
    INVALID_REQUEST_KEY = "invalid_request_key"
    ELECTION_IN_PROGRESS = "election_in_progress"
    ELECTION_NOT_FOUND = "election_not_found"
    RESULT_NOT_PUBLIC = "result_not_public"
    INVALID_STATUS = "invalid_status"
    VOTING_NOT_CLOSED = "voting_not_closed"
    INVALID_SOURCE = "invalid_source"
    INVALID_TALLY = "invalid_tally"
    CANDIDATE_CONFLICT = "candidate_conflict"
    INDEPENDENT_CERTIFICATION_REQUIRED = "independent_certification_required"
    INVALID_RUNOFF = "invalid_runoff"
    INVALID_RETRY = "invalid_retry"
    RETRY_REQUIRED = "retry_required"
    POLITICAL_CRISIS = "political_crisis"
    CRISIS_NOT_ACTIVE = "crisis_not_active"
    CRISIS_RESOLUTION_NOT_PROPOSED = "crisis_resolution_not_proposed"
    ELECTION_CANCELLED = "election_cancelled"
    ELECTION_NOT_CANCELLABLE = "election_not_cancellable"
    CANCELLATION_NOT_PROPOSED = "cancellation_not_proposed"
    REPLACEMENT_REQUIRED = "replacement_required"
    INVALID_REPLACEMENT = "invalid_replacement"
    NO_ACTIVE_PRESIDENT = "no_active_president"
    IMPEACHMENT_NOT_FOUND = "impeachment_not_found"
    IMPEACHMENT_CONFLICT = "impeachment_conflict"
    IMPEACHMENT_UNRECORDED = "impeachment_unrecorded"
    IMPEACHMENT_RECORDED = "impeachment_recorded"
    IMPEACHMENT_INSUFFICIENT_SUPPORT = "impeachment_insufficient_support"
    IMPEACHMENT_TERM_ENDED = "impeachment_term_ended"
    INVALID_IMPEACHMENT_TALLY = "invalid_impeachment_tally"


class GovernmentError(Exception):
    def __init__(self, reason: GovernmentErrorReason) -> None:
        self.reason = reason
        super().__init__(reason.value)


@dataclass(frozen=True, slots=True, kw_only=True)
class ElectionRules:
    min_eligible: int
    quorum_bp: int
    quorum_min: int
    parliament_seats: int
    term_days: int
    voting_hours: int
    extension_hours: int
    poll_hosts: frozenset[str]

    def __post_init__(self) -> None:
        for value, maximum in (
            (self.min_eligible, 10_000), (self.quorum_bp, _BASIS_POINTS),
            (self.quorum_min, 10_000), (self.parliament_seats, 100),
            (self.term_days, 3650), (self.voting_hours, 8760), (self.extension_hours, 8760),
        ):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError("Election rules require positive values within supported bounds")
        if not self.poll_hosts or any(
            not isinstance(host, str) or not host or any(char in host for char in "/:@?#\\ ")
            for host in self.poll_hosts
        ):
            raise ValueError("Poll source hosts must be configured as bare hostnames")


class GovernmentRepository(WalletRepository, Protocol):
    async def list_verified_admitted_citizens(self, guild_id: int) -> tuple[Citizen, ...]: ...

    async def list_verified_citizens(self, guild_id: int) -> tuple[Citizen, ...]: ...

    async def get_current_presidential_term(self, guild_id: int, at: datetime) -> tuple[int, OfficeTerm] | None: ...

    async def get_impeachment(self, guild_id: int, impeachment_id: int) -> Impeachment | None: ...

    async def get_impeachment_by_key(self, guild_id: int, key: str) -> Impeachment | None: ...

    async def create_impeachment(self, impeachment: Impeachment) -> Impeachment: ...

    async def list_impeachment_voters(self, guild_id: int, impeachment_id: int) -> tuple[int, ...] | None: ...

    async def bind_impeachment_source(self, guild_id: int, impeachment_id: int, source_url: str) -> bool: ...

    async def record_impeachment(self, impeachment: Impeachment) -> None: ...

    async def confirm_impeachment(self, impeachment: Impeachment) -> None: ...

    async def get_election(self, guild_id: int, election_id: int, *, lock: bool = False) -> Election | None: ...

    async def get_election_by_key(self, guild_id: int, key: str) -> Election | None: ...

    async def has_future_office_term(self, guild_id: int, office: OfficeKind, after: datetime) -> bool: ...

    async def get_latest_election(self, guild_id: int, office: OfficeKind) -> Election | None: ...

    async def lock_election_cycle(self, guild_id: int) -> None: ...

    async def get_crisis_resolution(self, guild_id: int, election_id: int) -> CrisisResolution | None: ...

    async def propose_crisis_resolution(
        self, guild_id: int, election_id: int, actor_citizen_id: int, reason: str, at: datetime,
    ) -> CrisisResolution: ...

    async def confirm_crisis_resolution(
        self, guild_id: int, election_id: int, actor_citizen_id: int, reason: str, at: datetime,
    ) -> CrisisResolution: ...

    async def propose_election_cancellation(
        self, guild_id: int, election_id: int, actor_citizen_id: int, reason: str, at: datetime,
    ) -> ElectionCancellation: ...

    async def confirm_election_cancellation(
        self, guild_id: int, election_id: int, actor_citizen_id: int, reason: str, at: datetime,
    ) -> ElectionCancellation: ...

    async def bind_poll_source(self, guild_id: int, election_id: int, source_url: str) -> bool:
        """Bind a canonical source to this election or reject its use by another election."""
        ...

    async def programs(self, guild_id: int, office: OfficeKind, election_id: int | None) -> tuple[Campaign, ...]: ...
    async def change_program(self, actor: Citizen, office: OfficeKind, body: str | None) -> None: ...
    async def save_link(self, election: Election, actor: Citizen, source: str, at: datetime) -> None: ...
    async def create_election(self, election: Election) -> Election | None: ...

    async def update_election(self, election: Election) -> None: ...

    async def apply_election(self, election: Election) -> tuple[OfficeTerm, ...]: ...

    async def list_offices(self, guild_id: int, at: datetime) -> tuple[OfficeTerm, ...]: ...

    async def list_results(self, guild_id: int, limit: int) -> tuple[Election, ...]: ...

    async def list_unfinished_elections(self, guild_id: int) -> tuple[Election, ...]: ...

    async def get_voter_snapshot(self, guild_id: int, election_id: int) -> tuple[int, ...] | None: ...

    async def list_office_role_assignments(
        self, discord_guild_id: int, at: datetime
    ) -> tuple[OfficeRoleAssignment, ...]: ...


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _reason(value: str) -> str:
    if not isinstance(value, str) or "\0" in value:
        raise GovernmentError(GovernmentErrorReason.INVALID_TEXT)
    value = value.strip()
    if not 1 <= len(value) <= 200:
        raise GovernmentError(GovernmentErrorReason.INVALID_TEXT)
    return value


def _validate_key(key: str) -> None:
    if (
        not isinstance(key, str)
        or not key.strip()
        or len(key) > MAX_IDEMPOTENCY_KEY_LENGTH
        or "\0" in key
    ):
        raise GovernmentError(GovernmentErrorReason.INVALID_REQUEST_KEY)


_DISCORD_HOST = re.compile(r"(?:(?:canary|ptb|www)\.)?discord(?:app)?\.com")
_MESSAGE_PATH = re.compile(r"/channels/([1-9][0-9]{0,19})/([1-9][0-9]{0,19})/([1-9][0-9]{0,19})/?")


def poll_source_key(source_url: str) -> str:
    parts = urlsplit(source_url)
    if _DISCORD_HOST.fullmatch(parts.hostname or "") and _MESSAGE_PATH.fullmatch(parts.path):
        return "https://discord.com" + parts.path.rstrip("/")
    return urlunsplit((parts.scheme, parts.hostname or "", parts.path.rstrip("/"), parts.query, ""))


def public_poll_source(source_url: str, allowed_hosts: frozenset[str], guild_id: int) -> str:
    if not isinstance(source_url, str) or not 1 <= len(source_url) <= 500 or any(
        char.isspace() or ord(char) < 32 or char == "\\" for char in source_url
    ):
        raise GovernmentError(GovernmentErrorReason.INVALID_SOURCE)
    try:
        parts = urlsplit(source_url)
        allowed = (
            parts.scheme == "https" and parts.hostname in allowed_hosts and parts.port in (None, 443)
            and parts.username is None and parts.password is None and bool(parts.path.strip("/"))
        )
    except ValueError:
        allowed = False
    if not allowed:
        raise GovernmentError(GovernmentErrorReason.INVALID_SOURCE)
    if _DISCORD_HOST.fullmatch(parts.hostname or ""):
        match = _MESSAGE_PATH.fullmatch(parts.path)
        if not match or int(match[1]) != guild_id or not all(is_discord_id(int(i)) for i in match.groups()):
            raise GovernmentError(GovernmentErrorReason.INVALID_SOURCE)
    return poll_source_key(source_url)


def poll_quorum(eligible: int, quorum_bp: int, quorum_min: int) -> int:
    return max(quorum_min, (eligible * quorum_bp + _BASIS_POINTS - 1) // _BASIS_POINTS)


class GovernmentService:
    def __init__(
        self,
        unit_of_work: Callable[[], AbstractAsyncContextManager[GovernmentRepository]],
        *,
        guild_id: int,
        authorize: Authorizer,
        commissioner_user_ids: Iterable[int],
        rules: ElectionRules,
        use_persisted_admission: bool = False,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        commissioners = tuple(commissioner_user_ids)
        if not all(is_discord_id(user_id) for user_id in commissioners):
            raise ValueError("Commissioner IDs must be Discord snowflakes")
        self._unit_of_work = unit_of_work
        self._guild_id = guild_id
        self._authorize = as_async_authorizer(authorize)
        self._commissioners = frozenset(commissioners)
        self._rules = rules
        self._use_persisted_admission = use_persisted_admission
        self._poll_hosts = frozenset(host.lower() for host in rules.poll_hosts)
        self._clock = clock

    async def campaigns(self, guild_id, user_id, office: OfficeKind) -> CampaignBoard:
        await self._authorize(guild_id, user_id)
        async with self._unit_of_work() as repo:
            actor = await self._verified(repo, user_id)
            await repo.lock_election_cycle(actor.guild_id)
            return await self._campaigns(repo, actor, office)

    async def _campaigns(self, repo, actor, office):
        if not isinstance(office, OfficeKind):
            raise GovernmentError(GovernmentErrorReason.INVALID_OFFICE)
        latest = await repo.get_latest_election(actor.guild_id, office)
        if latest and latest.certified_at is None and not latest.is_cancelled:
            raise GovernmentError(GovernmentErrorReason.ELECTION_IN_PROGRESS)
        if latest and latest.is_political_crisis_open:
            raise GovernmentError(GovernmentErrorReason.POLITICAL_CRISIS)
        voters = {c.discord_user_id for c in await self._eligible_voters(repo, actor.guild_id)}
        if actor.discord_user_id not in voters:
            raise CitizenshipAccessError(AccessDeniedReason.NOT_ALLOWED)
        entries = tuple(p for p in await repo.programs(actor.guild_id, office, None) if p.user_id in voters)
        seats = 1 if office == OfficeKind.PRESIDENT else self._rules.parliament_seats
        candidates = {p.user_id for p in entries}
        previous = latest.id if latest else 0
        if not self.is_commissioner(actor.discord_user_id):
            return CampaignBoard(office, previous, seats, entries, False)
        missing = []
        if len(voters) < self._rules.min_eligible:
            missing.append("voters")
        if len(candidates) < seats:
            missing.append("candidates")
        if not self._has_independent_commission(voters - candidates):
            missing.append("commission")
        if actor.discord_user_id in candidates:
            missing.append("conflict")
        if latest and (latest.is_cancelled or (latest.failed and latest.retry_of_id is None)):
            missing.append("previous")
        if await repo.has_future_office_term(actor.guild_id, office, self._clock()):
            missing.append("successor")
        return CampaignBoard(office, previous, seats, entries, not missing, tuple(missing), len(voters),
                             self._rules.min_eligible, len(self._commissioners & (voters - candidates)),
                             self._quorum(len(voters)))

    async def change_campaign(self, guild_id, user_id, board: CampaignBoard, body: str | None):
        await self._authorize(guild_id, user_id)
        if body is not None:
            body = body.strip()
            if not 1 <= len(body) <= 600 or "\0" in body:
                raise GovernmentError(GovernmentErrorReason.INVALID_TEXT)
        async with self._unit_of_work() as repo:
            actor = await self._verified(repo, user_id)
            await repo.lock_election_cycle(actor.guild_id)
            current = await self._campaigns(repo, actor, board.office)
            previous = next((p for p in board.entries if p.user_id == user_id), None)
            if board.previous != current.previous or previous != next(
                    (p for p in current.entries if p.user_id == user_id), None):
                raise GovernmentError(GovernmentErrorReason.CAMPAIGN_CHANGED)
            await repo.change_program(actor, board.office, body)

    async def publish_ballot(self, guild_id, user_id, election_id, url):
        async with self._commission_action(guild_id, user_id, election_id) as (repo, actor, election):
            source = self._validate_source(url)
            now = self._clock()
            if (election.status != ElectionStatus.OPEN or election.is_cancelled
                    or not election.opens_at <= now < election.closes_at):
                raise GovernmentError(GovernmentErrorReason.INVALID_STATUS)
            if election.ballot_url:
                if election.ballot_url != source:
                    raise GovernmentError(GovernmentErrorReason.INVALID_SOURCE)
                return election
            if not await repo.bind_poll_source(election.guild_id, election.id, source):
                raise GovernmentError(GovernmentErrorReason.INVALID_SOURCE)
            await repo.save_link(election, actor, source, now)
            return replace(election, ballot_url=source)

    async def open_election(
        self,
        guild_id: int | None,
        user_id: int,
        *,
        office: OfficeKind,
        candidate_user_ids: tuple[int, ...],
        reason: str,
        idempotency_key: str,
        runoff_of_id: int | None = None,
        retry_of_id: int | None = None,
        replacement_of_id: int | None = None,
        board: CampaignBoard | None = None,
    ) -> Election:
        await self._commissioner(guild_id, user_id)
        _validate_key(idempotency_key)
        reason = _reason(reason)
        if not isinstance(office, OfficeKind):
            raise GovernmentError(GovernmentErrorReason.INVALID_OFFICE)
        if any(not is_discord_id(candidate_id) for candidate_id in candidate_user_ids):
            raise GovernmentError(GovernmentErrorReason.INVALID_CANDIDATES)
        candidates = set(candidate_user_ids)
        if not candidates or len(candidates) != len(candidate_user_ids):
            raise GovernmentError(GovernmentErrorReason.INVALID_CANDIDATES)
        if user_id in candidates:
            raise GovernmentError(GovernmentErrorReason.CANDIDATE_CONFLICT)
        if runoff_of_id is not None and retry_of_id is not None and runoff_of_id != retry_of_id:
            raise GovernmentError(GovernmentErrorReason.INVALID_RETRY)
        parent_id = retry_of_id if retry_of_id is not None else runoff_of_id
        if replacement_of_id is not None and (parent_id is not None or type(replacement_of_id) is not int):
            raise GovernmentError(GovernmentErrorReason.INVALID_REPLACEMENT)

        async with self._unit_of_work() as repository:
            commissioner = await self._verified(repository, user_id, lock=True)
            existing = await repository.get_election_by_key(commissioner.guild_id, idempotency_key)
            if existing is not None:
                return self._replay_open(existing, commissioner.id, office, candidates, reason, parent_id, replacement_of_id)
            eligible = await self._eligible_voters(repository, commissioner.guild_id)
            by_discord_id = {citizen.discord_user_id: citizen for citizen in eligible}
            if self._use_persisted_admission and user_id not in by_discord_id:
                raise CitizenshipAccessError(AccessDeniedReason.NOT_ALLOWED)
            if len(eligible) < self._rules.min_eligible:
                raise GovernmentError(GovernmentErrorReason.INSUFFICIENT_ELIGIBLE)
            if not candidates.issubset(by_discord_id):
                raise GovernmentError(GovernmentErrorReason.INVALID_CANDIDATES)
            seats = 1 if office == OfficeKind.PRESIDENT else self._rules.parliament_seats
            term_days = self._rules.term_days
            now = self._clock()
            if await repository.has_future_office_term(commissioner.guild_id, office, now):
                raise GovernmentError(GovernmentErrorReason.ELECTION_IN_PROGRESS)
            # has_future_office_term locks the guild before reading the latest election.
            latest = await repository.get_latest_election(commissioner.guild_id, office)
            if board is not None:
                current = await self._campaigns(repository, commissioner, office)
                if not current.can_open or current != board or candidates != {p.user_id for p in current.entries}:
                    raise GovernmentError(GovernmentErrorReason.CAMPAIGN_CHANGED)
            if latest is not None and latest.is_political_crisis_open:
                raise GovernmentError(GovernmentErrorReason.POLITICAL_CRISIS)
            if parent_id is None and latest is not None and latest.failed and not latest.opens_political_crisis:
                raise GovernmentError(GovernmentErrorReason.RETRY_REQUIRED)
            if replacement_of_id is None and latest is not None and latest.is_cancelled:
                raise GovernmentError(GovernmentErrorReason.REPLACEMENT_REQUIRED)
            if parent_id is None and replacement_of_id is None and latest is not None and latest.certified_at is None:
                raise GovernmentError(GovernmentErrorReason.ELECTION_IN_PROGRESS)
            tie_parent_id = None
            if replacement_of_id is not None:
                if (
                    latest is None or latest.id != replacement_of_id or not latest.is_cancelled
                ):
                    raise GovernmentError(GovernmentErrorReason.INVALID_REPLACEMENT)
                if latest.runoff_of_id is not None:
                    remaining = set(latest.candidate_discord_user_ids) & by_discord_id.keys()
                    if len(remaining) >= latest.seats and candidates != remaining:
                        raise GovernmentError(GovernmentErrorReason.INVALID_REPLACEMENT)
                parent_id, tie_parent_id = latest.retry_of_id, latest.runoff_of_id
                seats, term_days = latest.seats, latest.term_days
            elif parent_id is not None:
                invalid = GovernmentErrorReason.INVALID_RUNOFF if runoff_of_id is not None else GovernmentErrorReason.INVALID_RETRY
                if (
                    type(parent_id) is not int or latest is None or parent_id != latest.id
                    or not latest.failed or latest.opens_political_crisis
                ):
                    raise GovernmentError(invalid)
                if latest.status == ElectionStatus.TIED:
                    if latest.protocol is None:
                        raise GovernmentError(GovernmentErrorReason.INVALID_RUNOFF)
                    remaining = self._runoff_candidates(latest) & by_discord_id.keys()
                    if len(remaining) >= latest.seats and candidates != remaining:
                        raise GovernmentError(GovernmentErrorReason.INVALID_RUNOFF)
                    tie_parent_id = latest.id
                seats, term_days = latest.seats, latest.term_days
            if len(candidates) < seats:
                raise GovernmentError(GovernmentErrorReason.INVALID_CANDIDATES)
            if not self._has_independent_commission(by_discord_id.keys() - candidates):
                raise GovernmentError(GovernmentErrorReason.INSUFFICIENT_COMMISSIONERS)
            quorum = self._quorum(len(eligible))
            if quorum > len(eligible):
                raise GovernmentError(GovernmentErrorReason.INSUFFICIENT_ELIGIBLE)
            ordered_candidates = sorted((by_discord_id[user] for user in candidates), key=lambda citizen: citizen.id)
            election = Election(
                id=0,
                guild_id=commissioner.guild_id,
                office=office,
                seats=seats,
                term_days=term_days,
                quorum=quorum,
                opens_at=now,
                closes_at=now + timedelta(hours=self._rules.voting_hours),
                opened_by_citizen_id=commissioner.id,
                reason=reason,
                request_key=idempotency_key,
                eligible_citizen_ids=tuple(sorted(citizen.id for citizen in eligible)),
                candidate_citizen_ids=tuple(citizen.id for citizen in ordered_candidates),
                candidate_discord_user_ids=tuple(citizen.discord_user_id for citizen in ordered_candidates),
                runoff_of_id=tie_parent_id,
                retry_of_id=parent_id,
                replacement_of_id=replacement_of_id,
                extension_hours=self._rules.extension_hours,
            )
            created = await repository.create_election(election)
            if created is not None:
                return created
            existing = await repository.get_election_by_key(commissioner.guild_id, idempotency_key)
            if existing is not None:
                return self._replay_open(existing, commissioner.id, office, candidates, reason, parent_id, replacement_of_id)
            raise GovernmentError(GovernmentErrorReason.ELECTION_IN_PROGRESS)

    async def record_protocol(
        self,
        guild_id: int | None,
        user_id: int,
        election_id: int,
        *,
        source_url: str,
        participants: int,
        tallies: Mapping[int, int],
        reason: str,
    ) -> Election:
        async with self._commission_action(guild_id, user_id, election_id) as (repository, actor, election):
            if election.is_cancelled:
                raise GovernmentError(GovernmentErrorReason.ELECTION_CANCELLED)
            source_key = self._validate_source(source_url)
            if election.ballot_url is not None and election.ballot_url != source_key:
                raise GovernmentError(GovernmentErrorReason.INVALID_SOURCE)
            if source_key.startswith("https://discord.com/channels/"):
                source_url = source_key
            reason = _reason(reason)
            candidate_tallies = self._validate_tallies(election, participants, tallies)
            previous = election.protocol
            now = self._clock()
            extension_closed = (
                election.status == ElectionStatus.EXTENDED
                and election.extended_until is not None
                and now >= election.extended_until
            )
            if not extension_closed and previous is not None and (
                poll_source_key(previous.source_url), previous.participants, previous.tallies,
                previous.recorded_by_citizen_id, previous.reason,
            ) == (source_key, participants, candidate_tallies, actor.id, reason):
                return election
            if election.status not in _VOTING:
                raise GovernmentError(GovernmentErrorReason.INVALID_STATUS)
            if now < (election.extended_until or election.closes_at):
                raise GovernmentError(GovernmentErrorReason.VOTING_NOT_CLOSED)
            if not await repository.bind_poll_source(election.guild_id, election.id, source_key):
                raise GovernmentError(GovernmentErrorReason.INVALID_SOURCE)

            winners = ()
            extended_until = election.extended_until
            if participants < election.quorum:
                if election.status == ElectionStatus.OPEN:
                    status = ElectionStatus.EXTENDED
                    extended_until = now + timedelta(hours=election.extension_hours)
                else:
                    status = ElectionStatus.NO_QUORUM
            else:
                winners = self._winners(candidate_tallies, election.seats)
                status = ElectionStatus.PENDING_CERTIFICATION if winners else ElectionStatus.TIED
            recorded = replace(
                election,
                status=status,
                extended_until=extended_until,
                protocol=ElectionProtocol(source_url, participants, candidate_tallies, winners, actor.id, now, reason),
            )
            await repository.update_election(recorded)
            return recorded

    async def certify_election(
        self, guild_id: int | None, user_id: int, election_id: int, *, reason: str
    ) -> Election:
        async with self._commission_action(guild_id, user_id, election_id) as (repository, actor, election):
            if election.is_cancelled:
                raise GovernmentError(GovernmentErrorReason.ELECTION_CANCELLED)
            reason = _reason(reason)
            if election.protocol is None:
                raise GovernmentError(GovernmentErrorReason.INVALID_STATUS)
            if actor.id == election.protocol.recorded_by_citizen_id:
                raise GovernmentError(GovernmentErrorReason.INDEPENDENT_CERTIFICATION_REQUIRED)
            if election.certified_at is not None:
                return election
            if election.status not in _CERTIFIABLE:
                raise GovernmentError(GovernmentErrorReason.INVALID_STATUS)
            status = election.status
            if status == ElectionStatus.PENDING_CERTIFICATION:
                status = ElectionStatus.APPLIED
            certified = replace(
                election,
                status=status,
                certified_by_citizen_id=actor.id,
                certified_at=self._clock(),
                certification_reason=reason,
            )
            if status == ElectionStatus.APPLIED:
                await repository.apply_election(certified)
            else:
                await repository.update_election(certified)
            return certified

    async def propose_election_cancellation(
        self, guild_id: int | None, user_id: int, election_id: int, *, reason: str,
    ) -> ElectionCancellation:
        async with self._commission_action(guild_id, user_id, election_id) as (repository, actor, election):
            reason = _reason(reason)
            if election.cancellation is not None:
                return election.cancellation
            await self._require_cancellable(repository, election)
            return await repository.propose_election_cancellation(
                election.guild_id, election.id, actor.id, reason, self._clock(),
            )

    async def confirm_election_cancellation(
        self, guild_id: int | None, user_id: int, election_id: int, *, reason: str,
    ) -> ElectionCancellation:
        async with self._commission_action(guild_id, user_id, election_id) as (repository, actor, election):
            reason = _reason(reason)
            cancellation = election.cancellation
            if cancellation is None:
                raise GovernmentError(GovernmentErrorReason.CANCELLATION_NOT_PROPOSED)
            if cancellation.proposed_by_citizen_id == actor.id:
                raise GovernmentError(GovernmentErrorReason.INDEPENDENT_CERTIFICATION_REQUIRED)
            if cancellation.confirmed_at is not None:
                return cancellation
            await self._require_cancellable(repository, election)
            return await repository.confirm_election_cancellation(
                election.guild_id, election.id, actor.id, reason, self._clock(),
            )

    @staticmethod
    async def _require_cancellable(repository: GovernmentRepository, election: Election) -> None:
        latest = await repository.get_latest_election(election.guild_id, election.office)
        if election.certified_at is not None or latest is None or latest.id != election.id:
            raise GovernmentError(GovernmentErrorReason.ELECTION_NOT_CANCELLABLE)

    async def propose_crisis_resolution(
        self, guild_id: int | None, user_id: int, election_id: int, *, reason: str,
    ) -> CrisisResolution:
        async with self._crisis_action(guild_id, user_id, election_id) as (repository, actor, election):
            reason = _reason(reason)
            if election.crisis_resolution is not None:
                return election.crisis_resolution
            await self._require_latest_crisis(repository, election)
            return await repository.propose_crisis_resolution(
                election.guild_id, election.id, actor.id, reason, self._clock(),
            )

    async def confirm_crisis_resolution(
        self, guild_id: int | None, user_id: int, election_id: int, *, reason: str,
    ) -> CrisisResolution:
        async with self._crisis_action(guild_id, user_id, election_id) as (repository, actor, election):
            reason = _reason(reason)
            resolution = election.crisis_resolution
            if resolution is None:
                raise GovernmentError(GovernmentErrorReason.CRISIS_RESOLUTION_NOT_PROPOSED)
            if resolution.proposed_by_citizen_id == actor.id:
                raise GovernmentError(GovernmentErrorReason.INDEPENDENT_CERTIFICATION_REQUIRED)
            if resolution.confirmed_at is not None:
                return resolution
            await self._require_latest_crisis(repository, election)
            return await repository.confirm_crisis_resolution(
                election.guild_id, election.id, actor.id, reason, self._clock(),
            )

    @asynccontextmanager
    async def _crisis_action(
        self, guild_id: int | None, user_id: int, election_id: int,
    ) -> AsyncIterator[tuple[GovernmentRepository, Citizen, Election]]:
        await self._commissioner(guild_id, user_id)
        async with self._unit_of_work() as repository:
            actor = await self._verified(repository, user_id, lock=True)
            await repository.lock_election_cycle(actor.guild_id)
            election = await self._election(repository, actor.guild_id, election_id)
            if not election.opens_political_crisis:
                raise GovernmentError(GovernmentErrorReason.CRISIS_NOT_ACTIVE)
            if actor.id in election.candidate_citizen_ids:
                raise GovernmentError(GovernmentErrorReason.CANDIDATE_CONFLICT)
            yield repository, actor, election

    @staticmethod
    async def _require_latest_crisis(repository: GovernmentRepository, election: Election) -> None:
        latest = await repository.get_latest_election(election.guild_id, election.office)
        if latest is None or latest.id != election.id or not latest.is_political_crisis_open:
            raise GovernmentError(GovernmentErrorReason.CRISIS_NOT_ACTIVE)

    async def open_impeachment(
        self, guild_id: int | None, user_id: int, *, idempotency_key: str,
    ) -> Impeachment:
        await self._commissioner(guild_id, user_id)
        _validate_key(idempotency_key)
        async with self._unit_of_work() as repository:
            actor = await self._verified(repository, user_id, lock=True)
            await repository.lock_election_cycle(actor.guild_id)
            prior = await repository.get_impeachment_by_key(actor.guild_id, idempotency_key)
            if prior is not None:
                if prior.opened_by_citizen_id != actor.id:
                    raise GovernmentError(GovernmentErrorReason.INVALID_REQUEST_KEY)
                return prior
            now = self._clock()
            active = await repository.get_current_presidential_term(actor.guild_id, now)
            if active is None:
                raise GovernmentError(GovernmentErrorReason.NO_ACTIVE_PRESIDENT)
            term_id, term = active
            if actor.id == term.holder_citizen_id:
                raise GovernmentError(GovernmentErrorReason.IMPEACHMENT_CONFLICT)
            eligible = await self._eligible_voters(repository, actor.guild_id)
            eligible_users = {citizen.discord_user_id for citizen in eligible}
            if self._use_persisted_admission and user_id not in eligible_users:
                raise CitizenshipAccessError(AccessDeniedReason.NOT_ALLOWED)
            quorum = self._quorum(len(eligible))
            if quorum > len(eligible):
                raise GovernmentError(GovernmentErrorReason.INSUFFICIENT_ELIGIBLE)
            if not self._has_independent_commission(eligible_users - {term.holder_discord_user_id}):
                raise GovernmentError(GovernmentErrorReason.INSUFFICIENT_COMMISSIONERS)
            return await repository.create_impeachment(Impeachment(
                id=0, guild_id=actor.guild_id, term_id=term_id, election_id=term.election_id,
                president_citizen_id=term.holder_citizen_id, president_discord_user_id=term.holder_discord_user_id,
                eligible_citizen_ids=tuple(sorted(citizen.id for citizen in eligible)), quorum=quorum,
                opened_by_citizen_id=actor.id, opened_at=now, request_key=idempotency_key,
            ))

    async def list_impeachment_voters(
        self, guild_id: int | None, user_id: int, impeachment_id: int,
    ) -> tuple[int, ...]:
        await self._commissioner(guild_id, user_id)
        self._check_impeachment_id(impeachment_id)
        async with self._unit_of_work() as repository:
            actor = await self._verified(repository, user_id)
            voters = await repository.list_impeachment_voters(actor.guild_id, impeachment_id)
            if voters is None:
                raise GovernmentError(GovernmentErrorReason.IMPEACHMENT_NOT_FOUND)
            return voters

    async def record_impeachment(
        self, guild_id: int | None, user_id: int, impeachment_id: int, *,
        source_url: str, participants: int, votes_for: int, reason: str,
    ) -> Impeachment:
        async with self._impeachment_action(guild_id, user_id, impeachment_id) as (repository, actor, ballot):
            source_key = self._validate_source(source_url)
            if source_key.startswith("https://discord.com/channels/"):
                source_url = source_key
            reason = _reason(reason)
            if (
                type(participants) is not int or not 0 <= participants <= len(ballot.eligible_citizen_ids)
                or type(votes_for) is not int or not 0 <= votes_for <= participants
            ):
                raise GovernmentError(GovernmentErrorReason.INVALID_IMPEACHMENT_TALLY)
            if ballot.source_url is not None:
                if (
                    poll_source_key(ballot.source_url), ballot.participants, ballot.votes_for,
                    ballot.recorded_by_citizen_id, ballot.public_reason,
                ) == (source_key, participants, votes_for, actor.id, reason):
                    return ballot
                raise GovernmentError(GovernmentErrorReason.IMPEACHMENT_RECORDED)

            now = self._clock()
            await self._require_current_impeachment_term(repository, ballot, now)
            if not await repository.bind_impeachment_source(ballot.guild_id, ballot.id, source_key):
                raise GovernmentError(GovernmentErrorReason.INVALID_SOURCE)
            recorded = replace(
                ballot, source_url=source_url, participants=participants, votes_for=votes_for,
                recorded_by_citizen_id=actor.id, recorded_at=now, public_reason=reason,
            )
            await repository.record_impeachment(recorded)
            return recorded

    async def confirm_impeachment(
        self, guild_id: int | None, user_id: int, impeachment_id: int, *, reason: str,
    ) -> Impeachment:
        async with self._impeachment_action(guild_id, user_id, impeachment_id) as (repository, actor, ballot):
            reason = _reason(reason)
            if ballot.recorded_by_citizen_id is None:
                raise GovernmentError(GovernmentErrorReason.IMPEACHMENT_UNRECORDED)
            if actor.id == ballot.recorded_by_citizen_id:
                raise GovernmentError(GovernmentErrorReason.IMPEACHMENT_CONFLICT)
            if ballot.confirmed_at is not None:
                return ballot
            if not ballot.has_support:
                raise GovernmentError(GovernmentErrorReason.IMPEACHMENT_INSUFFICIENT_SUPPORT)
            now = self._clock()
            await self._require_current_impeachment_term(repository, ballot, now)
            confirmed = replace(
                ballot, confirmed_by_citizen_id=actor.id, confirmed_at=now, confirmation_reason=reason,
            )
            await repository.confirm_impeachment(confirmed)
            return confirmed

    async def get_public_impeachment(
        self, guild_id: int | None, user_id: int, impeachment_id: int,
    ) -> Impeachment:
        self._public_access(guild_id, user_id)
        async with self._unit_of_work() as repository:
            internal_guild_id = await repository.ensure_guild(self._guild_id)
            ballot = await self._impeachment(repository, internal_guild_id, impeachment_id)
            return replace(ballot, eligible_citizen_ids=(), confirmation_reason=None)

    @asynccontextmanager
    async def _impeachment_action(
        self, guild_id: int | None, user_id: int, impeachment_id: int,
    ) -> AsyncIterator[tuple[GovernmentRepository, Citizen, Impeachment]]:
        await self._commissioner(guild_id, user_id)
        async with self._unit_of_work() as repository:
            actor = await self._verified(repository, user_id)
            ballot = await self._impeachment(repository, actor.guild_id, impeachment_id)
            if actor.id == ballot.president_citizen_id:
                raise GovernmentError(GovernmentErrorReason.IMPEACHMENT_CONFLICT)

            # Treasury operations and impeachment lock the holder before checking the term.
            locked = await repository.get_citizens(
                self._guild_id, (user_id, ballot.president_discord_user_id), lock=True,
            )
            if not any(citizen.id == actor.id and citizen.status == CitizenStatus.VERIFIED for citizen in locked):
                raise GovernmentError(GovernmentErrorReason.CITIZEN_NOT_VERIFIED)
            await repository.lock_election_cycle(actor.guild_id)
            ballot = await self._impeachment(repository, actor.guild_id, impeachment_id)
            yield repository, actor, ballot

    @staticmethod
    def _check_impeachment_id(impeachment_id: int) -> None:
        if type(impeachment_id) is not int or not 1 <= impeachment_id <= MAX_AMOUNT:
            raise GovernmentError(GovernmentErrorReason.IMPEACHMENT_NOT_FOUND)

    @staticmethod
    async def _impeachment(
        repository: GovernmentRepository, guild_id: int, impeachment_id: int,
    ) -> Impeachment:
        GovernmentService._check_impeachment_id(impeachment_id)
        ballot = await repository.get_impeachment(guild_id, impeachment_id)
        if ballot is None:
            raise GovernmentError(GovernmentErrorReason.IMPEACHMENT_NOT_FOUND)
        return ballot

    @staticmethod
    async def _require_current_impeachment_term(
        repository: GovernmentRepository, ballot: Impeachment, now: datetime,
    ) -> None:
        active = await repository.get_current_presidential_term(ballot.guild_id, now)
        if active is None or active[0] != ballot.term_id:
            raise GovernmentError(GovernmentErrorReason.IMPEACHMENT_TERM_ENDED)

    def _quorum(self, eligible: int) -> int:
        return poll_quorum(eligible, self._rules.quorum_bp, self._rules.quorum_min)

    async def list_offices(self, guild_id: int | None, user_id: int) -> tuple[OfficeTerm, ...]:
        self._public_access(guild_id, user_id)
        async with self._unit_of_work() as repository:
            internal_guild_id = await repository.ensure_guild(self._guild_id)
            return await repository.list_offices(internal_guild_id, self._clock())

    async def list_results(self, guild_id: int | None, user_id: int) -> tuple[Election, ...]:
        self._public_access(guild_id, user_id)
        async with self._unit_of_work() as repository:
            internal_guild_id = await repository.ensure_guild(self._guild_id)
            return tuple(self._public_election(election) for election in await repository.list_results(internal_guild_id, 10))

    def is_commissioner(self, user_id: int) -> bool:
        return user_id in self._commissioners

    async def ballots(self, guild_id: int | None, user_id: int) -> tuple[Ballot, ...]:
        """Only the candidate slate, for members of the saved electorate."""
        self._public_access(guild_id, user_id)
        async with self._unit_of_work() as repo:
            actor = await self._verified(repo, user_id)
            now = self._clock()
            return tuple([
                Ballot(e.id, e.office, e.seats, e.quorum, (e.extended_until or e.closes_at).astimezone(UTC),
                       e.candidate_discord_user_ids, e.ballot_url,
                       tuple(p for p in await repo.programs(actor.guild_id, e.office, e.id)
                             if p.user_id in e.candidate_discord_user_ids))
                for e in await repo.list_unfinished_elections(actor.guild_id)
                if actor.id in e.eligible_citizen_ids and not e.is_cancelled
                and e.status in _VOTING
                and e.opens_at <= now < (e.extended_until or e.closes_at)
            ])

    async def list_unfinished_elections(self, guild_id: int | None, user_id: int) -> tuple[Election, ...]:
        await self._commissioner(guild_id, user_id)
        async with self._unit_of_work() as repository:
            actor = await self._verified(repository, user_id)
            return await repository.list_unfinished_elections(actor.guild_id)

    async def get_public_result(self, guild_id: int | None, user_id: int, election_id: int) -> Election:
        self._public_access(guild_id, user_id)
        async with self._unit_of_work() as repository:
            internal_guild_id = await repository.ensure_guild(self._guild_id)
            election = await self._election(repository, internal_guild_id, election_id)
            if not election.is_cancelled and (election.status not in _PUBLIC_OUTCOMES or election.certified_at is None):
                raise GovernmentError(GovernmentErrorReason.RESULT_NOT_PUBLIC)
            return self._public_election(election)

    @staticmethod
    def _public_election(election: Election) -> Election:
        cancellation = election.cancellation
        if cancellation is None:
            return election
        if cancellation.confirmed_at is None:
            return replace(election, cancellation=None)
        return replace(election, protocol=None, ballot_url=None,
                       cancellation=replace(cancellation, confirmation_reason=None))

    async def get_election(self, guild_id: int | None, user_id: int, election_id: int) -> Election:
        await self._commissioner(guild_id, user_id)
        async with self._unit_of_work() as repository:
            actor = await self._verified(repository, user_id)
            return await self._election(repository, actor.guild_id, election_id)

    async def independent_review(self, guild_id, user_id, record: Election) -> frozenset[str]:
        """Controls for second signatures. The corresponding writes recheck after locking."""
        await self._commissioner(guild_id, user_id)
        async with self._unit_of_work() as repo:
            actor = await self._verified(repo, user_id)
            if actor.guild_id != record.guild_id or actor.id in record.candidate_citizen_ids:
                return frozenset()
            allowed = set()
            if record.protocol and record.protocol.recorded_by_citizen_id != actor.id:
                allowed.add("certify")
            if record.cancellation and record.cancellation.proposed_by_citizen_id != actor.id:
                allowed.add("cancel")
            if record.crisis_resolution and record.crisis_resolution.proposed_by_citizen_id != actor.id:
                allowed.add("crisis")
            return frozenset(allowed)

    async def list_voter_snapshot(self, guild_id: int | None, user_id: int, election_id: int) -> tuple[int, ...]:
        await self._commissioner(guild_id, user_id)
        if type(election_id) is not int or not 1 <= election_id <= MAX_AMOUNT:
            raise GovernmentError(GovernmentErrorReason.ELECTION_NOT_FOUND)
        async with self._unit_of_work() as repository:
            actor = await self._verified(repository, user_id)
            voters = await repository.get_voter_snapshot(actor.guild_id, election_id)
            if voters is None:
                raise GovernmentError(GovernmentErrorReason.ELECTION_NOT_FOUND)
            return voters

    async def office_role_assignments(self) -> tuple[OfficeRoleAssignment, ...]:
        async with self._unit_of_work() as repository:
            return await repository.list_office_role_assignments(self._guild_id, self._clock())

    @asynccontextmanager
    async def _commission_action(
        self, guild_id: int | None, user_id: int, election_id: int
    ) -> AsyncIterator[tuple[GovernmentRepository, Citizen, Election]]:
        await self._commissioner(guild_id, user_id)
        async with self._unit_of_work() as repository:
            actor = await self._verified(repository, user_id)
            election = await self._election(repository, actor.guild_id, election_id, lock=True)
            actor = await self._verified(repository, user_id, lock=True)
            if actor.id in election.candidate_citizen_ids:
                raise GovernmentError(GovernmentErrorReason.CANDIDATE_CONFLICT)
            yield repository, actor, election

    def _public_access(self, guild_id: int | None, user_id: int) -> None:
        if guild_id != self._guild_id:
            raise CitizenshipAccessError(AccessDeniedReason.WRONG_GUILD)
        if not is_discord_id(user_id):
            raise CitizenshipAccessError(AccessDeniedReason.NOT_ALLOWED)

    async def _commissioner(self, guild_id: int | None, user_id: int) -> None:
        await self._authorize(guild_id, user_id)
        if user_id not in self._commissioners:
            raise GovernmentError(GovernmentErrorReason.COMMISSIONER_REQUIRED)

    async def _eligible_voters(
        self, repository: GovernmentRepository, guild_id: int,
    ) -> tuple[Citizen, ...]:
        if self._use_persisted_admission:
            return await repository.list_verified_admitted_citizens(guild_id)

        admitted = []
        for citizen in await repository.list_verified_citizens(guild_id):
            try:
                await self._authorize(self._guild_id, citizen.discord_user_id)
            except CitizenshipAccessError:
                continue
            admitted.append(citizen)
        return tuple(admitted)

    def _has_independent_commission(self, eligible: set[int]) -> bool:
        return len(self._commissioners & eligible) >= 2

    async def _verified(self, repository: GovernmentRepository, user_id: int, *, lock: bool = False) -> Citizen:
        citizens = await repository.get_citizens(self._guild_id, (user_id,), lock=lock)
        if not citizens or citizens[0].status != CitizenStatus.VERIFIED:
            raise GovernmentError(GovernmentErrorReason.CITIZEN_NOT_VERIFIED)
        return citizens[0]

    @staticmethod
    async def _election(
        repository: GovernmentRepository, guild_id: int, election_id: int, *, lock: bool = False
    ) -> Election:
        if type(election_id) is not int or not 1 <= election_id <= MAX_AMOUNT:
            raise GovernmentError(GovernmentErrorReason.ELECTION_NOT_FOUND)
        election = await repository.get_election(guild_id, election_id, lock=lock)
        if election is None:
            raise GovernmentError(GovernmentErrorReason.ELECTION_NOT_FOUND)
        return election

    def _validate_source(self, source_url: str) -> str:
        return public_poll_source(source_url, self._poll_hosts, self._guild_id)

    @staticmethod
    def _validate_tallies(
        election: Election, participants: int, tallies: Mapping[int, int]
    ) -> tuple[CandidateTally, ...]:
        if (
            type(participants) is not int or not 0 <= participants <= len(election.eligible_citizen_ids)
            or set(tallies) != set(election.candidate_discord_user_ids)
            or any(not is_discord_id(candidate) for candidate in tallies)
            or any(type(votes) is not int or not 0 <= votes <= participants for votes in tallies.values())
            or sum(tallies.values()) > participants
        ):
            raise GovernmentError(GovernmentErrorReason.INVALID_TALLY)
        return tuple(
            CandidateTally(citizen_id, tallies[user_id], user_id)
            for citizen_id, user_id in zip(election.candidate_citizen_ids, election.candidate_discord_user_ids, strict=True)
        )

    @staticmethod
    def _winners(tallies: tuple[CandidateTally, ...], seats: int) -> tuple[int, ...]:
        ranked = sorted(tallies, key=lambda tally: (-tally.votes, tally.candidate_citizen_id))
        cutoff = ranked[seats - 1].votes
        if cutoff == 0 or (len(ranked) > seats and cutoff == ranked[seats].votes):
            return ()
        return tuple(tally.candidate_citizen_id for tally in ranked[:seats])

    @staticmethod
    def _runoff_candidates(parent: Election) -> set[int]:
        assert parent.protocol is not None
        if parent.office == OfficeKind.PARLIAMENT:
            return set(parent.candidate_discord_user_ids)
        highest = max(tally.votes for tally in parent.protocol.tallies)
        return {tally.candidate_discord_user_id for tally in parent.protocol.tallies if tally.votes == highest}

    @staticmethod
    def _replay_open(
        election: Election, actor_id: int, office: OfficeKind, candidates: set[int], reason: str,
        retry_of_id: int | None, replacement_of_id: int | None,
    ) -> Election:
        if (
            (election.opened_by_citizen_id, election.office, election.reason, election.replacement_of_id)
            != (actor_id, office, reason, replacement_of_id)
            or (replacement_of_id is None and election.retry_of_id != retry_of_id)
            or set(election.candidate_discord_user_ids) != candidates
        ):
            raise GovernmentError(GovernmentErrorReason.INVALID_REQUEST_KEY)
        return election
