"""Private, read-only projections for the Discord menu."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from civitas.app.agenda import Diagnostics, Notice
from civitas.app.court import CourtNomination
from civitas.app.court_appeals import FILING_PERIOD, appeal_conflicts
from civitas.app.law import reviewable_revision
from civitas.app.prosecutor import ProsecutorMotion
from civitas.domain.citizens import Citizen
from civitas.domain.jobs import JobClaimStatus
from civitas.domain.market import OrderStatus
from civitas.domain.private_jobs import PrivateJobStatus
from civitas.domain.treasury import ContractStatus

from .court_appeal_models import CourtAppealConfirmationRow, CourtAppealRow
from .court_appeals import PostgresCourtAppealRepository, _appeal_query, _to_appeal
from .court_case_models import CourtActDecisionRow, CourtCaseClosureRow, CourtCaseRecusalRow, CourtCaseRow, CourtCaseSubstituteRow
from .court_cases import _case_query, _to_case
from .court_models import CourtAppointmentRow, CourtApprovalRow, CourtNominationRow, CourtRemovalProposalRow
from .government import _effective_office_end
from .city import city_sites
from .districts import district_overview
from .government_models import PublicOfficeRow
from .jobs_models import WorkClaimRow, WorkTaskRow
from .law import _to_law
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


class PostgresAgendaRepository(PostgresCourtAppealRepository):
    async def districts(self, actor, senator, rules):
        return await district_overview(self._session, actor, senator, rules)

    async def public_sites(self, guild_id):
        return tuple(site for site, _ in await city_sites(self._session, guild_id))

    async def assignments(self, actor: Citizen, now: datetime, offices: set[str]) -> list[Notice]:
        uid, gid = actor.id, actor.guild_id
        items = []
        invitations = await self._session.scalars(text("""
            SELECT home_id FROM residence_guests WHERE guild_id=:guild AND guest_id=:actor AND NOT seen
            ORDER BY home_id
        """), {"guild": gid, "actor": uid})
        items.extend(Notice("visit", number) for number in invitations)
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
        pending = select(law).where(
            law.guild_id == gid, law.proposer_citizen_id != uid,
            ~select(LawConfirmationRow.revision_id).where(LawConfirmationRow.revision_id == law.id).exists(),
        )
        items = []
        for revision in await self._session.scalars(pending):
            if await reviewable_revision(self, _to_law(revision, None), now):
                items.append(Notice(revision.act_kind.lower(), revision.id))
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

    async def _substitutions(self, actor, offices, now, judge, prosecutor):
        case, sub, recusal = CourtCaseRow, CourtCaseSubstituteRow, CourtCaseRecusalRow
        gid, uid = actor.guild_id, actor.id
        president = select(PublicOfficeRow.holder_citizen_id).where(
            PublicOfficeRow.guild_id == gid, PublicOfficeRow.office == "PRESIDENT",
            PublicOfficeRow.starts_at <= now, _effective_office_end() > now,
        )
        # Several proposals may coexist. Once one is signed twice, all others are obsolete.
        approved = sub.__table__.alias("approved")
        filled = select(approved.c.id).where(
            approved.c.guild_id == gid, approved.c.case_id == sub.case_id,
            approved.c.role == sub.role, approved.c.second_signed_at.is_not(None),
        ).exists()
        unclosed = ~select(CourtCaseClosureRow.case_id).where(CourtCaseClosureRow.case_id == case.id).exists()
        undecided = ~select(CourtActDecisionRow.case_id).where(
            CourtActDecisionRow.guild_id == gid, CourtActDecisionRow.case_id == case.id,
        ).exists()

        def recused(role, incumbent):
            return select(recusal.case_id).where(
                recusal.guild_id == gid, recusal.case_id == case.id,
                recusal.role == role, recusal.actor_id == incumbent,
            ).exists()

        conflicts = {}
        if judge:
            incumbent = judge.candidate_citizen_id
            law = LawConfirmationRow
            signed_act = select(law.revision_id).where(
                law.guild_id == gid, law.revision_id == case.law_revision_id,
                or_(law.proposer_citizen_id == incumbent, law.confirmed_by_citizen_id == incumbent),
            ).exists()
            conflicts["JUDGE"] = and_(undecided, or_(
                recused("JUDGE", incumbent), case.filer_citizen_id == incumbent,
                case.respondent_citizen_id == incumbent, and_(case.kind == "ADMINISTRATIVE", signed_act),
            ))
        if prosecutor:
            incumbent = prosecutor.subject_citizen_id
            conflicts["PROSECUTOR"] = and_(
                case.for_state | case.against_state,
                or_(recused("PROSECUTOR", incumbent), case.respondent_citizen_id == incumbent),
            )

        items = []
        for role, required in conflicts.items():
            if "senator" in offices:
                pending = select(sub.id).join(case, case.id == sub.case_id).where(
                    sub.guild_id == gid, case.guild_id == gid, sub.role == role, sub.proposer_id.in_(president),
                    sub.proposer_id != uid, sub.candidate_id != uid, sub.first_senator_id.is_distinct_from(uid),
                    ~filled, unclosed, required,
                )
                items.extend(Notice("sign_" + role.lower(), number)
                             for number in await self._session.scalars(pending))
            if "president" in offices:
                proposed = select(sub.id).where(
                    sub.guild_id == gid, sub.case_id == case.id, sub.role == role,
                    or_(sub.second_signed_at.is_not(None), sub.proposer_id == uid),
                ).exists()
                needed = select(case.id).where(case.guild_id == gid, unclosed, undecided, required, ~proposed)
                items.extend(Notice("replace_" + role.lower(), number)
                             for number in await self._session.scalars(needed))
        return items

    async def court_notices(self, discord_guild_id: int, actor: Citizen, offices: set[str], now: datetime,
                            judge: CourtNomination | None, prosecutor: ProsecutorMotion | None) -> list[Notice]:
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
            case.guild_id == gid, CourtActDecisionRow.case_id.is_(None), CourtCaseClosureRow.case_id.is_(None), visible,
        ))
        items = []
        for row in rows:
            record = _to_case(*row)
            kind = "paused" if record.paused else "hearing" if record.hearing_at else "case"
            items.append(Notice(kind, record.id, None if record.paused else record.hearing_at))
        decision = CourtActDecisionRow
        deadlines = (
            select(case.id, decision.decided_at)
            .join(decision, decision.case_id == case.id)
            .where(
                case.guild_id == gid, decision.guild_id == gid,
                decision.decided_at.between(now - FILING_PERIOD, now),
                ~select(CourtAppealRow.case_id).where(CourtAppealRow.case_id == case.id).exists(),
                or_(case.respondent_citizen_id == uid, ~case.for_state & (case.filer_citizen_id == uid),
                    (case.for_state | case.against_state) & assigned("PROSECUTOR", "prosecutor" in offices)),
            )
        )
        for number, decided_at in await self._session.execute(deadlines):
            items.append(Notice("appeal_deadline", number, decided_at + FILING_PERIOD))
        if offices & {"senator", "president"}:
            items.extend(await self._substitutions(actor, offices, now, judge, prosecutor))
        appeals = _appeal_query(CourtAppealRow.guild_id == gid, CourtAppealRow.case_id.in_(_open_appeals(gid)))
        for row in await self._session.execute(appeals):
            appeal = _to_appeal(*row)
            if (appeal.opened_at and appeal.closes_at and appeal.opened_at <= now < appeal.closes_at
                    and actor.discord_user_id in appeal.eligible_user_ids):
                items.append(Notice("appeal_vote", appeal.case_id, appeal.closes_at))
            elif "commission" in offices and uid not in await appeal_conflicts(self, discord_guild_id, appeal):
                tally = await self.get_appeal_tally(gid, appeal.case_id, appeal.round_number)
                if not tally or tally.recorded_by_citizen_id != uid:
                    items.append(Notice("appeal", appeal.case_id, appeal.closes_at))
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
        # Only references and dates. Do not load evidence, submissions or financial details.
        items = []
        for table, kind in ((OrderRow, "order_dispute"), (PrivateJobRow, "job_dispute")):
            rows = await self._session.execute(select(table.id, table.deadline).where(
                table.guild_id == gid, table.status == "DISPUTED",
            ))
            items.extend(Notice(kind, number, deadline) for number, deadline in rows)
        disputes = len(items)
        late = (await self._session.execute(select(PrivateJobRow.id, PrivateJobRow.deadline).where(
            PrivateJobRow.guild_id == gid, PrivateJobRow.deadline <= now,
            PrivateJobRow.status.in_([PrivateJobStatus.OPEN, PrivateJobStatus.CLAIMED, PrivateJobStatus.SUBMITTED]),
        ))).all()
        items.extend(Notice("job_late", number, deadline) for number, deadline in late)
        claims = await self._session.execute(select(WorkClaimRow.task_id, WorkClaimRow.submitted_at).where(
            WorkClaimRow.guild_id == gid, WorkClaimRow.status == JobClaimStatus.SUBMITTED,
        ))
        items.extend(Notice("pending_npc", number, submitted) for number, submitted in claims)
        appeals = (await self._session.execute(select(CourtAppealRow.case_id, CourtAppealRow.filed_at).where(
            CourtAppealRow.case_id.in_(_open_appeals(gid)),
        ))).all()
        items.extend(Notice("pending_appeal", number, filed) for number, filed in appeals)
        for vote in await self.list_unfinished_elections(gid):
            closes = vote.extended_until or vote.closes_at
            if closes <= now:
                items.append(Notice("pending_election", vote.id, closes))
        items.sort(key=lambda item: (item.at or now, item.kind, item.reference))
        open_cases = await self._session.scalar(select(func.count()).select_from(CourtCaseRow).where(
            CourtCaseRow.guild_id == gid,
            ~select(CourtActDecisionRow.case_id).where(CourtActDecisionRow.case_id == CourtCaseRow.id).exists(),
            ~select(CourtCaseClosureRow.case_id).where(CourtCaseClosureRow.case_id == CourtCaseRow.id).exists(),
        ))
        judge = await self.get_active_court_nomination(guild_id, now) if open_cases else None
        return Diagnostics(bool(read_only), len(active & commissioners), len(active & reviewers),
                           len(active & arbiters), disputes, len(late), len(appeals), open_cases,
                           judge is not None, tuple(items))


class PostgresAgendaUnitOfWork:
    def __init__(self, engine: AsyncEngine) -> None:
        self._sessions = async_sessionmaker(engine)

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[PostgresAgendaRepository]:
        async with self._sessions.begin() as session:
            yield PostgresAgendaRepository(session)
