from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, insert, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from civitas.app.government import Campaign
from civitas.domain.citizens import Citizen, CitizenStatus
from civitas.domain.government import (
    CandidateTally, CrisisResolution, Election, ElectionCancellation, ElectionProtocol, ElectionStatus, Impeachment, OfficeKind,
    OfficeRoleAssignment, OfficeTerm,
)

from .admission_models import AdmittedUserRow
from .citizens import _to_citizen
from .court_appeal_models import CourtAppealOpeningRow
from .government_models import (
    ElectionCancellationConfirmationRow, ElectionCancellationProposalRow, ElectionCertificationRow,
    ElectionCrisisConfirmationRow, ElectionCrisisProposalRow, ElectionPollSourceRow, ElectionProtocolRow,
    ElectionRow, ImpeachmentBallotRow, ImpeachmentConfirmationRow, ImpeachmentProtocolRow, PublicOfficeRow,
)
from .models import CitizenRow, GuildRow
from .private_jobs import PostgresPrivateJobRepository


def _protocol(row: ElectionProtocolRow | None) -> ElectionProtocol | None:
    if row is None:
        return None
    return ElectionProtocol(
        source_url=row.source_url,
        participants=row.participants,
        tallies=tuple(CandidateTally(*item) for item in row.tallies),
        winners=tuple(row.winners),
        recorded_by_citizen_id=row.recorded_by_citizen_id,
        recorded_at=row.recorded_at.astimezone(UTC),
        reason=row.reason,
    )


def _election(
    row: ElectionRow,
    evidence: ElectionProtocolRow | None,
    certificate: ElectionCertificationRow | None,
    resolution: CrisisResolution | None = None,
    cancellation: ElectionCancellation | None = None,
) -> Election:
    return Election(
        id=row.id, guild_id=row.guild_id, office=OfficeKind(row.office),
        seats=row.seats, term_days=row.term_days, quorum=row.quorum,
        opens_at=row.opens_at.astimezone(UTC), closes_at=row.closes_at.astimezone(UTC),
        opened_by_citizen_id=row.opened_by_citizen_id, reason=row.reason, request_key=row.request_key,
        eligible_citizen_ids=tuple(row.eligible_citizen_ids),
        candidate_citizen_ids=tuple(row.candidate_citizen_ids), status=ElectionStatus(row.status),
        protocol=_protocol(evidence),
        extended_until=row.extended_until.astimezone(UTC) if row.extended_until else None,
        certified_by_citizen_id=certificate.certified_by_citizen_id if certificate else None,
        certified_at=certificate.certified_at.astimezone(UTC) if certificate else None,
        certification_reason=certificate.reason if certificate else None,
        runoff_of_id=row.runoff_of_id, extension_hours=row.extension_hours,
        retry_of_id=row.retry_of_id if row.retry_of_id is not None else row.runoff_of_id,
        candidate_discord_user_ids=tuple(int(user_id) for user_id in row.candidate_discord_user_ids),
        crisis_resolution=resolution,
        replacement_of_id=row.replacement_of_id, cancellation=cancellation,
    )


def _term(row: PublicOfficeRow, discord_user_id: int) -> OfficeTerm:
    return OfficeTerm(
        election_id=row.election_id, office=OfficeKind(row.office), seat=row.seat,
        holder_citizen_id=row.holder_citizen_id, holder_discord_user_id=discord_user_id,
        starts_at=row.starts_at.astimezone(UTC), ends_at=row.ends_at.astimezone(UTC),
    )


def _effective_office_end() -> ColumnElement[datetime]:
    early_end = select(ImpeachmentConfirmationRow.confirmed_at).where(
        ImpeachmentConfirmationRow.term_id == PublicOfficeRow.id,
        ImpeachmentConfirmationRow.guild_id == PublicOfficeRow.guild_id,
    ).correlate(PublicOfficeRow).scalar_subquery()
    return func.coalesce(early_end, PublicOfficeRow.ends_at)


def _impeachment(
    ballot: ImpeachmentBallotRow,
    term: PublicOfficeRow,
    protocol: ImpeachmentProtocolRow | None,
    confirmation: ImpeachmentConfirmationRow | None,
    discord_user_id: int,
) -> Impeachment:
    return Impeachment(
        id=ballot.id, guild_id=ballot.guild_id, term_id=ballot.term_id, election_id=term.election_id,
        president_citizen_id=term.holder_citizen_id, president_discord_user_id=discord_user_id,
        eligible_citizen_ids=tuple(ballot.eligible_citizen_ids), quorum=ballot.quorum,
        opened_by_citizen_id=ballot.opened_by_citizen_id, opened_at=ballot.opened_at.astimezone(UTC),
        request_key=ballot.request_key, source_url=protocol.source_url if protocol else None,
        participants=protocol.participants if protocol else None, votes_for=protocol.votes_for if protocol else None,
        recorded_by_citizen_id=protocol.recorded_by_citizen_id if protocol else None,
        recorded_at=protocol.recorded_at.astimezone(UTC) if protocol else None,
        public_reason=protocol.public_reason if protocol else None,
        confirmed_by_citizen_id=confirmation.confirmed_by_citizen_id if confirmation else None,
        confirmed_at=confirmation.confirmed_at.astimezone(UTC) if confirmation else None,
        confirmation_reason=confirmation.confirmation_reason if confirmation else None,
    )


class PostgresGovernmentRepository(PostgresPrivateJobRepository):
    async def occupation(self, guild: int, actor: int, at: datetime):
        from civitas.app.profile import Occupation

        row = (await self._session.execute(text("""
            SELECT EXISTS(SELECT FROM civic_mandates WHERE guild_id=:g AND citizen_id=:a
                     AND role='JUDGE' AND starts_at<=:at AND ends_at>:at),
                   EXISTS(SELECT FROM civic_mandates WHERE guild_id=:g AND citizen_id=:a
                     AND role='PROSECUTOR' AND starts_at<=:at AND ends_at>:at),
                   job.name_ru, job.name_en
              FROM (SELECT 1) base LEFT JOIN active_occupations job ON job.guild_id=:g AND job.citizen_id=:a
        """), dict(g=guild, a=actor, at=at))).one()
        return Occupation(*row)

    async def list_verified_citizens(self, guild_id: int) -> tuple[Citizen, ...]:
        rows = await self._session.scalars(
            select(CitizenRow).where(
                CitizenRow.guild_id == guild_id, CitizenRow.status == CitizenStatus.VERIFIED.value
            ).order_by(CitizenRow.id)
        )
        return tuple(_to_citizen(row) for row in rows)

    async def list_verified_admitted_citizens(self, guild_id: int) -> tuple[Citizen, ...]:
        rows = await self._session.scalars(
            select(CitizenRow)
            .join(GuildRow, GuildRow.id == CitizenRow.guild_id)
            .outerjoin(
                AdmittedUserRow,
                (AdmittedUserRow.discord_guild_id == GuildRow.discord_guild_id)
                & (AdmittedUserRow.discord_user_id == CitizenRow.discord_user_id),
            )
            .where(CitizenRow.guild_id == guild_id, CitizenRow.status == CitizenStatus.VERIFIED.value,
                   AdmittedUserRow.allowed.is_not(False))
            .order_by(CitizenRow.id)
        )
        return tuple(_to_citizen(row) for row in rows)

    async def get_voter_snapshot(self, guild_id: int, election_id: int) -> tuple[int, ...] | None:
        citizen_ids = await self._session.scalar(select(ElectionRow.eligible_citizen_ids).where(
            ElectionRow.guild_id == guild_id, ElectionRow.id == election_id,
        ))
        if citizen_ids is None:
            return None
        discord_ids = await self._session.scalars(select(CitizenRow.discord_user_id).where(
            CitizenRow.guild_id == guild_id, CitizenRow.id.in_(citizen_ids),
        ).order_by(CitizenRow.discord_user_id))
        return tuple(int(discord_id) for discord_id in discord_ids)

    async def _election_with_evidence(self, row: ElectionRow) -> Election:
        evidence = await self._session.scalar(
            select(ElectionProtocolRow).where(ElectionProtocolRow.election_id == row.id)
            .order_by(ElectionProtocolRow.round_number.desc()).limit(1)
        )
        certificate = await self._session.get(ElectionCertificationRow, row.id)
        resolution = None
        if certificate is not None and row.status in (ElectionStatus.TIED, ElectionStatus.NO_QUORUM) and (
            row.retry_of_id is not None or row.runoff_of_id is not None
        ):
            resolution = await self.get_crisis_resolution(row.guild_id, row.id)
        cancellation = None if certificate is not None else await self.get_election_cancellation(row.guild_id, row.id)
        record = _election(row, evidence, certificate, resolution, cancellation)
        if row.status in (ElectionStatus.OPEN, ElectionStatus.EXTENDED):
            links = await self._ballot_links(row.guild_id, [row.id])
            return replace(record, ballot_url=links.get(row.id))
        return record

    async def _ballot_links(self, guild_id: int, ids: list[int]) -> dict[int, str]:
        if not ids:
            return {}
        rows = await self._session.execute(text("""
            SELECT election_id, source_url FROM election_links
            WHERE guild_id=:guild AND election_id=ANY(:ids)
        """), {"guild": guild_id, "ids": ids})
        return dict(rows.all())

    async def programs(self, guild_id, office, election_id):
        rows = await self._session.execute(text("""
            SELECT p.id, c.discord_user_id, p.program FROM campaign_programs p
            JOIN citizens c ON c.id=p.citizen_id AND c.guild_id=p.guild_id
            WHERE p.guild_id=:guild AND p.office=:office AND p.election_id IS NOT DISTINCT FROM :election
            ORDER BY p.citizen_id
        """), {"guild": guild_id, "office": office.value, "election": election_id})
        return tuple(Campaign(n, int(user), body) for n, user, body in rows)

    async def change_program(self, actor, office, body):
        params = {"guild": actor.guild_id, "office": office.value, "citizen": actor.id}
        await self._session.execute(text("""
            DELETE FROM campaign_programs WHERE guild_id=:guild AND office=:office
            AND citizen_id=:citizen AND election_id IS NULL
        """), params)
        if body is not None:
            await self._session.execute(text("""
                INSERT INTO campaign_programs (guild_id, office, citizen_id, program)
                VALUES (:guild, :office, :citizen, :body)
            """), params | {"body": body})

    async def save_link(self, election, actor, source, at):
        await self._session.execute(text("""
            INSERT INTO election_links(guild_id,election_id,actor_id,source_url,published_at)
            VALUES (:guild,:election,:actor,:source,:at)
        """), {"guild": election.guild_id, "election": election.id, "actor": actor.id, "source": source, "at": at})

    async def _get_election(
        self, guild_id: int, criterion: ColumnElement[bool], *, lock: bool = False
    ) -> Election | None:
        statement = select(ElectionRow).where(ElectionRow.guild_id == guild_id, criterion)
        if lock:
            statement = statement.with_for_update(key_share=True)
        row = await self._session.scalar(statement)
        return await self._election_with_evidence(row) if row is not None else None

    async def get_election(self, guild_id: int, election_id: int, *, lock: bool = False) -> Election | None:
        return await self._get_election(guild_id, ElectionRow.id == election_id, lock=lock)

    async def get_election_by_key(self, guild_id: int, key: str) -> Election | None:
        return await self._get_election(guild_id, ElectionRow.request_key == key)

    async def get_latest_election(self, guild_id: int, office: OfficeKind) -> Election | None:
        row = await self._session.scalar(select(ElectionRow).where(
            ElectionRow.guild_id == guild_id, ElectionRow.office == office.value,
        ).order_by(ElectionRow.id.desc()).limit(1))
        return await self._election_with_evidence(row) if row is not None else None

    async def lock_election_cycle(self, guild_id: int) -> None:
        await self._session.scalar(
            select(GuildRow.id).where(GuildRow.id == guild_id).with_for_update(key_share=True)
        )

    async def has_future_office_term(self, guild_id: int, office: OfficeKind, after: datetime) -> bool:
        await self.lock_election_cycle(guild_id)
        future = select(PublicOfficeRow.id).where(
            PublicOfficeRow.guild_id == guild_id, PublicOfficeRow.office == office.value,
            PublicOfficeRow.starts_at > after,
        )
        return bool(await self._session.scalar(select(future.exists())))

    async def get_crisis_resolution(self, guild_id: int, election_id: int) -> CrisisResolution | None:
        row = (await self._session.execute(
            select(ElectionCrisisProposalRow, ElectionCrisisConfirmationRow)
            .outerjoin(ElectionCrisisConfirmationRow)
            .where(ElectionCrisisProposalRow.guild_id == guild_id, ElectionCrisisProposalRow.election_id == election_id)
        )).one_or_none()
        if row is None:
            return None
        proposal, confirmation = row
        return CrisisResolution(
            election_id=election_id, proposed_by_citizen_id=proposal.actor_citizen_id,
            proposed_at=proposal.occurred_at.astimezone(UTC), proposal_reason=proposal.reason,
            confirmed_by_citizen_id=confirmation.actor_citizen_id if confirmation else None,
            confirmed_at=confirmation.occurred_at.astimezone(UTC) if confirmation else None,
            confirmation_reason=confirmation.reason if confirmation else None,
        )

    async def propose_crisis_resolution(
        self, guild_id: int, election_id: int, actor_citizen_id: int, reason: str, at: datetime,
    ) -> CrisisResolution:
        await self._session.execute(insert(ElectionCrisisProposalRow).values(
            guild_id=guild_id, election_id=election_id, actor_citizen_id=actor_citizen_id, reason=reason, occurred_at=at,
        ))
        return CrisisResolution(election_id, actor_citizen_id, at, reason)

    async def confirm_crisis_resolution(
        self, guild_id: int, election_id: int, actor_citizen_id: int, reason: str, at: datetime,
    ) -> CrisisResolution:
        await self._session.execute(insert(ElectionCrisisConfirmationRow).values(
            guild_id=guild_id, election_id=election_id, actor_citizen_id=actor_citizen_id, reason=reason, occurred_at=at,
        ))
        resolution = await self.get_crisis_resolution(guild_id, election_id)
        assert resolution is not None
        return resolution

    async def get_election_cancellation(self, guild_id: int, election_id: int) -> ElectionCancellation | None:
        row = (await self._session.execute(
            select(ElectionCancellationProposalRow, ElectionCancellationConfirmationRow)
            .outerjoin(ElectionCancellationConfirmationRow)
            .where(
                ElectionCancellationProposalRow.guild_id == guild_id,
                ElectionCancellationProposalRow.election_id == election_id,
            )
        )).one_or_none()
        if row is None:
            return None
        proposal, confirmation = row
        return ElectionCancellation(
            election_id=election_id, proposed_by_citizen_id=proposal.actor_citizen_id,
            proposed_at=proposal.occurred_at.astimezone(UTC), public_reason=proposal.reason,
            confirmed_by_citizen_id=confirmation.actor_citizen_id if confirmation else None,
            confirmed_at=confirmation.occurred_at.astimezone(UTC) if confirmation else None,
            confirmation_reason=confirmation.reason if confirmation else None,
        )

    async def propose_election_cancellation(
        self, guild_id: int, election_id: int, actor_citizen_id: int, reason: str, at: datetime,
    ) -> ElectionCancellation:
        await self._session.execute(insert(ElectionCancellationProposalRow).values(
            guild_id=guild_id, election_id=election_id, actor_citizen_id=actor_citizen_id, reason=reason, occurred_at=at,
        ))
        return ElectionCancellation(election_id, actor_citizen_id, at, reason)

    async def confirm_election_cancellation(
        self, guild_id: int, election_id: int, actor_citizen_id: int, reason: str, at: datetime,
    ) -> ElectionCancellation:
        await self._session.execute(insert(ElectionCancellationConfirmationRow).values(
            guild_id=guild_id, election_id=election_id, actor_citizen_id=actor_citizen_id, reason=reason, occurred_at=at,
        ))
        cancellation = await self.get_election_cancellation(guild_id, election_id)
        assert cancellation is not None
        return cancellation

    async def _has_active_election(self, guild_id: int, office: OfficeKind) -> bool:
        active = select(ElectionRow.id).where(
            ElectionRow.guild_id == guild_id, ElectionRow.office == office.value, ~ElectionRow.cancelled,
            ElectionRow.status.in_([
                ElectionStatus.OPEN.value, ElectionStatus.EXTENDED.value,
                ElectionStatus.PENDING_CERTIFICATION.value,
            ]),
        )
        return bool(await self._session.scalar(select(active.exists())))

    async def _source_in_use(
        self, guild_id: int, source_url: str, *, election_id: int | None = None, impeachment_id: int | None = None,
    ) -> bool:
        """Check all three registries under the same guild lock, including pre-normalization links."""
        def matches(column):
            key = func.civitas_election_source_key(column)
            if source_url.startswith("https://discord.com/channels/"):
                key = func.regexp_replace(
                    func.split_part(key, "?", 1), r"^https://((canary|ptb|www)\.)?discord(app)?\.com/",
                    "https://discord.com/",
                )
            return key == source_url

        election = select(ElectionPollSourceRow.election_id).where(
            ElectionPollSourceRow.guild_id == guild_id, matches(ElectionPollSourceRow.source_url),
        )
        if election_id is not None:
            election = election.where(ElectionPollSourceRow.election_id != election_id)
        impeachment = select(ImpeachmentProtocolRow.impeachment_id).where(
            ImpeachmentProtocolRow.guild_id == guild_id, matches(ImpeachmentProtocolRow.source_url),
        )
        if impeachment_id is not None:
            impeachment = impeachment.where(ImpeachmentProtocolRow.impeachment_id != impeachment_id)
        appeal = select(CourtAppealOpeningRow.case_id).where(
            CourtAppealOpeningRow.guild_id == guild_id, matches(CourtAppealOpeningRow.source_url),
        )
        return bool(await self._session.scalar(select(or_(election.exists(), impeachment.exists(), appeal.exists()))))

    async def bind_poll_source(self, guild_id: int, election_id: int, source_url: str) -> bool:
        await self.lock_election_cycle(guild_id)
        if await self._source_in_use(guild_id, source_url, election_id=election_id):
            return False
        await self._session.execute(
            pg_insert(ElectionPollSourceRow).values(
                guild_id=guild_id, election_id=election_id, source_url=source_url,
            ).on_conflict_do_nothing()
        )
        owner = await self._session.scalar(select(ElectionPollSourceRow.election_id).where(
            ElectionPollSourceRow.guild_id == guild_id, ElectionPollSourceRow.source_url == source_url,
        ))
        return owner == election_id

    async def bind_impeachment_source(self, guild_id: int, impeachment_id: int, source_url: str) -> bool:
        await self.lock_election_cycle(guild_id)
        return not await self._source_in_use(guild_id, source_url, impeachment_id=impeachment_id)

    async def create_election(self, election: Election) -> Election | None:
        # Certification locks the election before the guild. A visible active
        # row makes an insert pointless and could otherwise wait on its update.
        if await self._has_active_election(election.guild_id, election.office):
            return None
        row = await self._session.scalar(
            pg_insert(ElectionRow).values(
                guild_id=election.guild_id, office=election.office.value,
                seats=election.seats, term_days=election.term_days, quorum=election.quorum,
                opens_at=election.opens_at, closes_at=election.closes_at,
                opened_by_citizen_id=election.opened_by_citizen_id, reason=election.reason,
                request_key=election.request_key, eligible_citizen_ids=list(election.eligible_citizen_ids),
                candidate_citizen_ids=list(election.candidate_citizen_ids),
                candidate_discord_user_ids=[Decimal(user_id) for user_id in election.candidate_discord_user_ids],
                status=election.status.value, runoff_of_id=election.runoff_of_id, retry_of_id=election.retry_of_id,
                replacement_of_id=election.replacement_of_id,
                extension_hours=election.extension_hours,
            ).on_conflict_do_nothing().returning(ElectionRow)
        )
        if row is None:
            return None
        await self._freeze_programs(row)
        return _election(row, None, None)

    async def _freeze_programs(self, row: ElectionRow) -> None:
        await self._session.execute(text("""
            UPDATE campaign_programs SET election_id=:number WHERE guild_id=:guild
            AND office=:office AND election_id IS NULL
        """), {"guild": row.guild_id, "office": row.office, "number": row.id})

    async def update_election(self, election: Election) -> None:
        row = (
            await self._session.scalars(
                select(ElectionRow).where(
                    ElectionRow.id == election.id, ElectionRow.guild_id == election.guild_id
                )
            )
        ).one()
        previous = ElectionStatus(row.status)
        if previous != election.status:
            await self._session.execute(
                update(ElectionRow).where(ElectionRow.id == election.id).values(
                    status=election.status.value, extended_until=election.extended_until
                )
            )
        if election.protocol is not None and previous in (ElectionStatus.OPEN, ElectionStatus.EXTENDED):
            protocol = election.protocol
            await self._session.execute(insert(ElectionProtocolRow).values(
                guild_id=election.guild_id, election_id=election.id,
                round_number=1 if previous is ElectionStatus.OPEN else 2,
                source_url=protocol.source_url, participants=protocol.participants,
                tallies=[
                    [item.candidate_citizen_id, item.votes, item.candidate_discord_user_id]
                    for item in protocol.tallies
                ],
                winners=list(protocol.winners), recorded_by_citizen_id=protocol.recorded_by_citizen_id,
                recorded_at=protocol.recorded_at, reason=protocol.reason,
            ))
        if election.certified_by_citizen_id is not None:
            await self._session.execute(insert(ElectionCertificationRow).values(
                guild_id=election.guild_id, election_id=election.id,
                certified_by_citizen_id=election.certified_by_citizen_id,
                certified_at=election.certified_at, reason=election.certification_reason,
            ))

    async def apply_election(self, election: Election) -> tuple[OfficeTerm, ...]:
        assert election.certified_at is not None and election.protocol is not None
        await self._session.scalar(
            select(GuildRow.id).where(GuildRow.id == election.guild_id).with_for_update(key_share=True)
        )
        latest_end = await self._session.scalar(
            select(func.max(_effective_office_end())).where(
                PublicOfficeRow.guild_id == election.guild_id, PublicOfficeRow.office == election.office.value
            )
        )
        starts_at = max(election.certified_at, latest_end) if latest_end is not None else election.certified_at
        ends_at = starts_at + timedelta(days=election.term_days)
        await self.update_election(election)
        await self._session.execute(insert(PublicOfficeRow), [
            {
                "guild_id": election.guild_id, "election_id": election.id, "office": election.office.value,
                "seat": seat, "holder_citizen_id": citizen_id, "starts_at": starts_at, "ends_at": ends_at,
            }
            for seat, citizen_id in enumerate(election.protocol.winners, start=1)
        ])
        return await self.list_election_terms(election.guild_id, election.id)

    async def list_election_terms(self, guild_id: int, election_id: int) -> tuple[OfficeTerm, ...]:
        rows = await self._session.execute(
            select(PublicOfficeRow, CitizenRow.discord_user_id)
            .join(CitizenRow, CitizenRow.id == PublicOfficeRow.holder_citizen_id)
            .where(PublicOfficeRow.guild_id == guild_id, PublicOfficeRow.election_id == election_id)
            .order_by(PublicOfficeRow.seat)
        )
        return tuple(_term(row, int(user_id)) for row, user_id in rows)

    async def list_offices(self, guild_id: int, at: datetime) -> tuple[OfficeTerm, ...]:
        rows = await self._session.execute(
            select(PublicOfficeRow, CitizenRow.discord_user_id)
            .join(CitizenRow, CitizenRow.id == PublicOfficeRow.holder_citizen_id)
            .where(
                PublicOfficeRow.guild_id == guild_id,
                PublicOfficeRow.starts_at <= at, _effective_office_end() > at,
                CitizenRow.status == CitizenStatus.VERIFIED.value,
            ).order_by(PublicOfficeRow.office, PublicOfficeRow.seat)
        )
        return tuple(_term(row, int(user_id)) for row, user_id in rows)

    async def has_active_office(
        self, guild_id: int, citizen_id: int, office: OfficeKind, at: datetime
    ) -> bool:
        active = select(PublicOfficeRow.id).join(CitizenRow, CitizenRow.id == PublicOfficeRow.holder_citizen_id).where(
            PublicOfficeRow.guild_id == guild_id, PublicOfficeRow.holder_citizen_id == citizen_id,
            PublicOfficeRow.office == office.value, PublicOfficeRow.starts_at <= at, _effective_office_end() > at,
            CitizenRow.status == CitizenStatus.VERIFIED.value,
        )
        return bool(await self._session.scalar(select(active.exists())))

    async def list_office_role_assignments(
        self, discord_guild_id: int, at: datetime
    ) -> tuple[OfficeRoleAssignment, ...]:
        rows = await self._session.execute(
            select(
                PublicOfficeRow.office, CitizenRow.discord_user_id,
                func.bool_or(
                    (PublicOfficeRow.starts_at <= at) & (_effective_office_end() > at)
                    & (CitizenRow.status == CitizenStatus.VERIFIED.value)
                ),
            )
            .join(CitizenRow, CitizenRow.id == PublicOfficeRow.holder_citizen_id)
            .join(GuildRow, GuildRow.id == PublicOfficeRow.guild_id)
            .where(GuildRow.discord_guild_id == Decimal(discord_guild_id))
            .group_by(PublicOfficeRow.office, CitizenRow.discord_user_id)
            .order_by(PublicOfficeRow.office, CitizenRow.discord_user_id)
        )
        return tuple(OfficeRoleAssignment(OfficeKind(office), int(user_id), active) for office, user_id, active in rows)

    async def get_current_presidential_term(self, guild_id: int, at: datetime) -> tuple[int, OfficeTerm] | None:
        current = (await self._session.execute(
            select(PublicOfficeRow, CitizenRow.discord_user_id)
            .join(CitizenRow, CitizenRow.id == PublicOfficeRow.holder_citizen_id)
            .where(
                PublicOfficeRow.guild_id == guild_id, PublicOfficeRow.office == OfficeKind.PRESIDENT.value,
                PublicOfficeRow.starts_at <= at, _effective_office_end() > at,
            )
        )).one_or_none()
        if current is None:
            return None
        term, user_id = current
        return term.id, _term(term, int(user_id))

    async def _get_impeachment(self, guild_id: int, criterion: ColumnElement[bool]) -> Impeachment | None:
        row = (await self._session.execute(
            select(ImpeachmentBallotRow, PublicOfficeRow, ImpeachmentProtocolRow, ImpeachmentConfirmationRow,
                   CitizenRow.discord_user_id)
            .join(PublicOfficeRow, PublicOfficeRow.id == ImpeachmentBallotRow.term_id)
            .join(CitizenRow, CitizenRow.id == PublicOfficeRow.holder_citizen_id)
            .outerjoin(ImpeachmentProtocolRow, ImpeachmentProtocolRow.impeachment_id == ImpeachmentBallotRow.id)
            .outerjoin(
                ImpeachmentConfirmationRow, ImpeachmentConfirmationRow.impeachment_id == ImpeachmentBallotRow.id,
            )
            .where(ImpeachmentBallotRow.guild_id == guild_id, criterion)
        )).one_or_none()
        if row is None:
            return None
        ballot, term, protocol, confirmation, user_id = row
        return _impeachment(ballot, term, protocol, confirmation, int(user_id))

    async def get_impeachment(self, guild_id: int, impeachment_id: int) -> Impeachment | None:
        return await self._get_impeachment(guild_id, ImpeachmentBallotRow.id == impeachment_id)

    async def get_impeachment_by_key(self, guild_id: int, key: str) -> Impeachment | None:
        return await self._get_impeachment(guild_id, ImpeachmentBallotRow.request_key == key)

    async def create_impeachment(self, impeachment: Impeachment) -> Impeachment:
        impeachment_id = await self._session.scalar(insert(ImpeachmentBallotRow).values(
            guild_id=impeachment.guild_id, term_id=impeachment.term_id,
            eligible_citizen_ids=list(impeachment.eligible_citizen_ids), quorum=impeachment.quorum,
            opened_by_citizen_id=impeachment.opened_by_citizen_id, opened_at=impeachment.opened_at,
            request_key=impeachment.request_key,
        ).returning(ImpeachmentBallotRow.id))
        assert impeachment_id is not None
        created = await self.get_impeachment(impeachment.guild_id, impeachment_id)
        assert created is not None
        return created

    async def list_impeachment_voters(self, guild_id: int, impeachment_id: int) -> tuple[int, ...] | None:
        citizen_ids = await self._session.scalar(select(ImpeachmentBallotRow.eligible_citizen_ids).where(
            ImpeachmentBallotRow.guild_id == guild_id, ImpeachmentBallotRow.id == impeachment_id,
        ))
        if citizen_ids is None:
            return None
        discord_ids = await self._session.scalars(select(CitizenRow.discord_user_id).where(
            CitizenRow.guild_id == guild_id, CitizenRow.id.in_(citizen_ids),
        ).order_by(CitizenRow.discord_user_id))
        return tuple(int(discord_id) for discord_id in discord_ids)

    async def record_impeachment(self, impeachment: Impeachment) -> None:
        await self._session.execute(insert(ImpeachmentProtocolRow).values(
            guild_id=impeachment.guild_id, impeachment_id=impeachment.id, source_url=impeachment.source_url,
            participants=impeachment.participants, votes_for=impeachment.votes_for,
            recorded_by_citizen_id=impeachment.recorded_by_citizen_id, recorded_at=impeachment.recorded_at,
            public_reason=impeachment.public_reason,
        ))

    async def confirm_impeachment(self, impeachment: Impeachment) -> None:
        await self._session.execute(insert(ImpeachmentConfirmationRow).values(
            term_id=impeachment.term_id, guild_id=impeachment.guild_id, impeachment_id=impeachment.id,
            confirmed_by_citizen_id=impeachment.confirmed_by_citizen_id, confirmed_at=impeachment.confirmed_at,
            confirmation_reason=impeachment.confirmation_reason,
        ))

    async def list_results(self, guild_id: int, limit: int) -> tuple[Election, ...]:
        rows = (
            await self._session.scalars(
                select(ElectionRow)
                .outerjoin(ElectionCertificationRow, ElectionCertificationRow.election_id == ElectionRow.id)
                .outerjoin(ElectionCancellationConfirmationRow, ElectionCancellationConfirmationRow.election_id == ElectionRow.id)
                .where(ElectionRow.guild_id == guild_id, or_(
                    ElectionCertificationRow.election_id.is_not(None),
                    ElectionCancellationConfirmationRow.election_id.is_not(None),
                ))
                .order_by(func.coalesce(
                    ElectionCertificationRow.certified_at, ElectionCancellationConfirmationRow.occurred_at,
                ).desc(), ElectionRow.id.desc()).limit(limit)
            )
        ).all()
        return tuple([await self._election_with_evidence(row) for row in rows])

    async def list_unfinished_elections(self, guild_id: int) -> tuple[Election, ...]:
        rows = await self._session.scalars(
            select(ElectionRow)
            .outerjoin(ElectionCertificationRow, ElectionCertificationRow.election_id == ElectionRow.id)
            .where(ElectionRow.guild_id == guild_id, ElectionCertificationRow.election_id.is_(None), ~ElectionRow.cancelled)
            .order_by(ElectionRow.opens_at.desc(), ElectionRow.id.desc()).limit(10)
        )
        records = rows.all()
        links = await self._ballot_links(guild_id, [row.id for row in records])
        return tuple(replace(_election(row, None, None), ballot_url=links.get(row.id)) for row in records)


class PostgresGovernmentUnitOfWork:
    def __init__(self, engine: AsyncEngine) -> None:
        self._sessions = async_sessionmaker(engine)

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[PostgresGovernmentRepository]:
        async with self._sessions.begin() as session:
            yield PostgresGovernmentRepository(session)
