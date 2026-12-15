"""Private, read-only projections for the Discord menu."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from civitas.app.agenda import Diagnostics, Notice
from civitas.app.court import CourtNomination
from civitas.app.prosecutor import ProsecutorMotion
from civitas.domain.citizens import Citizen
from civitas.domain.jobs import JobClaimStatus
from civitas.domain.market import OrderStatus
from civitas.domain.private_jobs import PrivateJobStatus
from civitas.domain.treasury import ContractStatus

from .court_appeal_models import CourtAppealConfirmationRow, CourtAppealRow
from .court_case_models import CourtActDecisionRow, CourtCaseRecusalRow, CourtCaseRow, CourtCaseSubstituteRow
from .court_cases import PostgresCourtCaseRepository, _case_query, _to_case
from .court_models import CourtAppointmentRow, CourtApprovalRow, CourtNominationRow, CourtRemovalProposalRow
from .government import _effective_office_end
from .city import city_sites
from .districts import district_overview
from .government_models import PublicOfficeRow
from .jobs_models import WorkClaimRow, WorkTaskRow
from .law_models import LawConfirmationRow, LawRevisionRow
from .maintenance_models import EconomyMaintenanceRow
from .market_models import OrderRow
from .models import GuildRow
from .private_job_models import PrivateJobRow
from .prosecutor_models import ProsecutorApprovalRow, ProsecutorMotionRow, ProsecutorResolutionRow
from .treasury_models import StateContractRow


def _open_appeals(guild_id: int):
    return select(CourtAppealRow.case_id).where(
        CourtAppealRow.guild_id == guild_id,
        ~select(CourtAppealConfirmationRow.case_id).where(
            CourtAppealConfirmationRow.case_id == CourtAppealRow.case_id,
            CourtAppealConfirmationRow.outcome != "EXTENDED",
        ).exists(),
    )


class PostgresAgendaRepository(PostgresCourtCaseRepository):
    async def districts(self, actor, senator, rules):
        return await district_overview(self._session, actor, senator, rules)

    async def public_sites(self, guild_id):
        return tuple(site for site, _ in await city_sites(self._session, guild_id))

    async def assignments(self, actor: Citizen, now: datetime, offices: set[str]) -> list[Notice]:
        uid, gid = actor.id, actor.guild_id
        items = []
        arbiter = "arbiter" in offices
        order = OrderRow
        buying = order.buyer_citizen_id == uid
        selling = order.seller_citizen_id == uid
        orders = select(order.id, order.status, order.deadline).where(order.guild_id == gid, or_(
            selling & (order.status == OrderStatus.FUNDED),
            buying & (order.status == OrderStatus.DELIVERED),
            and_(arbiter, ~selling, ~buying, order.status == OrderStatus.DISPUTED),
        ))
        orders_by_status = {OrderStatus.FUNDED: "deliver", OrderStatus.DELIVERED: "accept",
                            OrderStatus.DISPUTED: "order_dispute"}
        for number, status, deadline in await self._session.execute(orders):
            items.append(Notice(orders_by_status[status], number, deadline))

        job = PrivateJobRow
        owner = job.owner_citizen_id == uid
        worker = job.worker_citizen_id == uid
        late = job.deadline <= now
        pending = (PrivateJobStatus.OPEN, PrivateJobStatus.CLAIMED, PrivateJobStatus.SUBMITTED)
        jobs = select(job.id, job.status, job.deadline, owner).where(job.guild_id == gid, or_(
            worker & (job.status == PrivateJobStatus.CLAIMED),
            owner & ((job.status == PrivateJobStatus.SUBMITTED) | (late & job.status.in_(pending))),
            and_(arbiter, ~owner, job.worker_citizen_id.is_distinct_from(uid),
                 (job.status == PrivateJobStatus.DISPUTED) | (late & job.status.in_(pending))),
        ))
        for number, status, deadline, mine in await self._session.execute(jobs):
            if status == PrivateJobStatus.DISPUTED:
                kind = "job_dispute"
            elif status == PrivateJobStatus.SUBMITTED and mine:
                kind = "job_accept"
            else:
                kind = "job_late" if deadline <= now else "job_submit"
            items.append(Notice(kind, number, deadline))

        claim, task = WorkClaimRow, WorkTaskRow
        claims = select(task.id, task.expires_at, claim.citizen_id).join(claim, claim.task_id == task.id).where(
            claim.guild_id == gid, task.guild_id == gid, or_(
                and_(claim.citizen_id == uid, claim.status == JobClaimStatus.CLAIMED, task.expires_at > now),
                and_("reviewer" in offices, claim.citizen_id != uid, claim.status == JobClaimStatus.SUBMITTED),
            ),
        )
        for number, expires, claimant in await self._session.execute(claims):
            items.append(Notice("npc_submit" if claimant == uid else "npc_review", number, expires))

        contract = StateContractRow
        contracts = select(contract.id, contract.deadline, contract.status).where(contract.guild_id == gid, or_(
            and_(contract.recipient_citizen_id == uid, contract.status == ContractStatus.RESERVED, contract.deadline > now),
            and_("senator" in offices, contract.recipient_citizen_id != uid, contract.proposer_citizen_id != uid,
                 or_(contract.status == ContractStatus.SUBMITTED,
                     and_(contract.status == ContractStatus.PROPOSED, contract.deadline > now))),
        ))
        for number, deadline, status in await self._session.execute(contracts):
            items.append(Notice("contract_submit" if status == ContractStatus.RESERVED else "contract_check",
                                number, deadline))
        return items

    async def signatures(self, actor: Citizen, now: datetime, incumbent: CourtNomination | None,
                         prosecutor: ProsecutorMotion | None) -> list[Notice]:
        uid, gid = actor.id, actor.guild_id
        law = LawRevisionRow
        pending = select(law.id, law.act_kind).where(
            law.guild_id == gid, law.proposer_citizen_id != uid,
            ~select(LawConfirmationRow.revision_id).where(LawConfirmationRow.revision_id == law.id).exists(),
        )
        items = [Notice(kind.lower(), number) for number, kind in await self._session.execute(pending)]
        terms = select(PublicOfficeRow.id).where(
            PublicOfficeRow.guild_id == gid, PublicOfficeRow.starts_at <= now, _effective_office_end() > now,
        )
        judge, signature = CourtNominationRow, CourtApprovalRow
        nominations = select(judge.id).where(
            judge.guild_id == gid, judge.president_term_id.in_(terms),
            judge.proposer_citizen_id != uid, judge.candidate_citizen_id != uid,
            ~select(signature.nomination_id).where(signature.nomination_id == judge.id,
                                                  signature.deputy_citizen_id == uid).exists(),
            ~select(CourtAppointmentRow.nomination_id).where(CourtAppointmentRow.nomination_id == judge.id).exists(),
        )
        if incumbent is None:
            items.extend(Notice("nomination", n) for n in await self._session.scalars(nominations))
        elif incumbent.candidate_citizen_id != uid:
            removal = CourtRemovalProposalRow
            proposals = select(removal.id).where(
                removal.guild_id == gid, removal.president_term_id.in_(terms), removal.nomination_id == incumbent.id,
                removal.proposer_id != uid, removal.first_senator_id.is_distinct_from(uid),
                removal.second_senator_id.is_(None),
            )
            items.extend(Notice("removal", n) for n in await self._session.scalars(proposals))
        motion, approval = ProsecutorMotionRow, ProsecutorApprovalRow
        motions = select(motion.id).where(
            motion.guild_id == gid, motion.president_term_id.in_(terms),
            motion.appointment_id == (prosecutor.id if prosecutor else None),
            motion.proposer_citizen_id != uid, motion.subject_citizen_id != uid,
            ~select(approval.motion_id).where(approval.motion_id == motion.id, approval.senator_citizen_id == uid).exists(),
            ~select(ProsecutorResolutionRow.motion_id).where(ProsecutorResolutionRow.motion_id == motion.id).exists(),
        )
        items.extend(Notice("motion", n) for n in await self._session.scalars(motions))
        return items

    async def court_notices(self, actor: Citizen, offices: set[str]) -> list[Notice]:
        uid, gid = actor.id, actor.guild_id
        case, sub, recusal = CourtCaseRow, CourtCaseSubstituteRow, CourtCaseRecusalRow

        def assigned(role: str, incumbent: bool):
            substitute = select(sub.candidate_id).where(
                sub.case_id == case.id, sub.role == role, sub.second_signed_at.is_not(None),
            ).correlate(case).scalar_subquery()
            recused = select(recusal.case_id).where(
                recusal.case_id == case.id, recusal.actor_id == uid, recusal.role == role,
            ).correlate(case).exists()
            return and_(~recused, or_(substitute == uid, and_(incumbent, substitute.is_(None))))

        visible = or_(
            case.respondent_citizen_id == uid, ~case.for_state & (case.filer_citizen_id == uid),
            assigned("JUDGE", "judge" in offices),
            (case.for_state | case.against_state) & assigned("PROSECUTOR", "prosecutor" in offices),
        )
        rows = await self._session.execute(_case_query(
            case.guild_id == gid, CourtActDecisionRow.case_id.is_(None), visible,
        ))
        items = []
        for row in rows:
            record = _to_case(*row)
            kind = "paused" if record.paused else "hearing" if record.hearing_at else "case"
            items.append(Notice(kind, record.id, None if record.paused else record.hearing_at))
        if "commission" in offices:
            items.extend(Notice("appeal", n) for n in await self._session.scalars(_open_appeals(gid)))
        return items

    async def diagnostics(self, guild_id: int, now: datetime, commissioners: frozenset[int],
                          reviewers: frozenset[int], arbiters: frozenset[int]) -> Diagnostics:
        gid = await self._session.scalar(select(GuildRow.id).where(GuildRow.discord_guild_id == guild_id))
        if gid is None:
            return Diagnostics(False, 0, 0, 0, 0, 0, 0)
        active = {c.discord_user_id for c in await self.list_verified_admitted_citizens(gid)}
        read_only = await self._session.scalar(select(EconomyMaintenanceRow.read_only).where(
            EconomyMaintenanceRow.guild_id == gid,
        ))
        disputes = 0
        for table in (OrderRow, PrivateJobRow):
            disputes += await self._session.scalar(select(func.count()).select_from(table).where(
                table.guild_id == gid, table.status == "DISPUTED",
            ))
        late = await self._session.scalar(select(func.count()).select_from(PrivateJobRow).where(
            PrivateJobRow.guild_id == gid, PrivateJobRow.deadline <= now,
            PrivateJobRow.status.in_([PrivateJobStatus.OPEN, PrivateJobStatus.CLAIMED, PrivateJobStatus.SUBMITTED]),
        ))
        appeals = await self._session.scalar(select(func.count()).select_from(_open_appeals(gid).subquery()))
        return Diagnostics(bool(read_only), len(active & commissioners), len(active & reviewers),
                           len(active & arbiters), disputes, late, appeals)


class PostgresAgendaUnitOfWork:
    def __init__(self, engine: AsyncEngine) -> None:
        self._sessions = async_sessionmaker(engine)

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[PostgresAgendaRepository]:
        async with self._sessions.begin() as session:
            yield PostgresAgendaRepository(session)
