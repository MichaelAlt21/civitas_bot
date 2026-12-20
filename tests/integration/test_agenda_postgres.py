from datetime import timedelta

import pytest

from civitas.app.admission import AdmissionService
from civitas.app.agenda import Agenda, AgendaService, Notice
from civitas.app.law import LawService
from civitas.infrastructure.db.admission import PostgresAdmissionUnitOfWork
from civitas.infrastructure.db.agenda import PostgresAgendaUnitOfWork
from civitas.infrastructure.db.law import PostgresLawUnitOfWork
import test_court_postgres as court
from test_court_postgres import appeal_docket, court_docket, elected_offices
import test_market_postgres as market
import test_npc_jobs_postgres as npc
import test_private_jobs_postgres as work
from test_private_jobs_postgres import scenario

pytestmark = pytest.mark.asyncio


async def test_npc_queue_excludes_self_review_and_resolved_claims(pg_engine):
    guild = npc.GUILD
    _, _, jobs, _ = await npc._setup(pg_engine)
    admission = AdmissionService(PostgresAdmissionUnitOfWork(pg_engine), guild_id=guild)
    await admission.initialize((*npc.WORKERS, *npc.REVIEWERS))
    agenda = AgendaService(
        PostgresAgendaUnitOfWork(pg_engine), guild_id=guild, commissioners=frozenset(),
        reviewers=frozenset(npc.REVIEWERS), arbiters=frozenset(), operators=frozenset({909}),
        government_enabled=False, clock=lambda: npc.NOW,
    )
    reviewer, worker = npc.REVIEWERS
    task = await jobs.publish(guild, reviewer, category=npc.JobCategory.SERVICES, title="Summary", reward=20,
                              requirements="Event summary", expires_at=npc.NOW + timedelta(days=1))
    await jobs.claim(guild, worker, task.id)
    assert (await agenda.load(guild, worker)).items == (Notice("npc_submit", task.id, task.expires_at),)
    await jobs.submit(guild, worker, task.id, "Private evidence")
    assert not (await agenda.load(guild, worker)).items
    assert not (await agenda.load(guild, npc.WORKERS[0])).items
    assert (await agenda.load(guild, reviewer)).items == (Notice("npc_review", task.id, task.expires_at),)
    report = (await agenda.load(guild, 909)).diagnostics
    assert report.pending == (Notice("pending_npc", task.id, npc.NOW),)
    assert "Private evidence" not in str(report)
    await npc._approve(jobs, task.id)
    assert not (await agenda.load(guild, 909)).diagnostics.pending
    assert not (await agenda.load(guild, reviewer)).items


def _court_agenda(pg_engine, clock):
    return AgendaService(
        PostgresAgendaUnitOfWork(pg_engine), guild_id=court.GUILD,
        commissioners=frozenset({court.RECORDER, court.CERTIFIER, court.OBSERVER}), reviewers=frozenset(),
        arbiters=frozenset(), operators=frozenset(), government_enabled=True, clock=clock,
    )


async def test_recusal_appointment_moves_from_president_to_independent_senators(pg_engine, court_docket):
    cases, clock = court_docket
    agenda = _court_agenda(pg_engine, clock)
    guild = court.GUILD
    case = await cases.file_civil(guild, court.PRESIDENT, respondent_user_id=court.CERTIFIER,
                                  statement="Private evidence", idempotency_key="recuse")
    assert await cases.recusal_options(guild, court.NOMINEE, case.id) == ("JUDGE",)
    await cases.recuse(guild, court.NOMINEE, case.id, role="JUDGE")
    assert not await cases.recusal_options(guild, court.NOMINEE, case.id)
    needed = Notice("replace_judge", case.id)
    assert needed in (await agenda.load(guild, court.PRESIDENT)).items
    proposal = await cases.propose_case_judge(guild, court.PRESIDENT, case.id, court.OBSERVER,
                                              idempotency_key="appoint")
    assert needed not in (await agenda.load(guild, court.PRESIDENT)).items
    signature = Notice("sign_judge", proposal)
    for senator in (court.DEPUTY_1, court.DEPUTY_2):
        assert signature in (await agenda.load(guild, senator)).items
        assert await cases.can_sign_substitute(guild, senator, proposal, role="JUDGE")
        await cases.approve_case_judge(guild, senator, proposal)
        assert signature not in (await agenda.load(guild, senator)).items
        assert not await cases.can_sign_substitute(guild, senator, proposal, role="JUDGE")
    assert not (await agenda.load(guild, court.DEPUTY_1)).items
    assert Notice("case", case.id) in (await agenda.load(guild, court.OBSERVER)).items
    conflict = await cases.file_civil(guild, court.NOMINEE, respondent_user_id=court.CERTIFIER,
                                      statement="Judge is a party", idempotency_key="conflict")
    assert Notice("replace_judge", conflict.id) in (await agenda.load(guild, court.PRESIDENT)).items
    state_case = await cases.file_civil(guild, court.RECORDER, respondent_user_id=court.CERTIFIER,
                                        for_state=True, statement="State claim", idempotency_key="state")
    await cases.recuse(guild, court.RECORDER, state_case.id, role="PROSECUTOR")
    assert Notice("replace_prosecutor", state_case.id) in (await agenda.load(guild, court.PRESIDENT)).items
    state_proposal = await cases.propose_case_substitute(
        guild, court.PRESIDENT, state_case.id, court.OBSERVER, idempotency_key="state-candidate", role="PROSECUTOR",
    )
    assert Notice("sign_prosecutor", state_proposal) in (await agenda.load(guild, court.DEPUTY_2)).items
    await court.operator_docket(pg_engine, clock).close_case(
        guild, 909, state_case.id, reason="Duplicate", expected_hearing_at=None,
    )
    assert Notice("sign_prosecutor", state_proposal) not in (await agenda.load(guild, court.DEPUTY_2)).items
    assert Notice("case", state_case.id) not in (await agenda.load(guild, court.CERTIFIER)).items
    with pytest.raises(court.CourtCaseError, match="closed"):
        await cases.approve_case_substitute(guild, court.DEPUTY_2, state_proposal, role="PROSECUTOR")


async def test_appeal_actions_follow_snapshot_and_independent_signatures(pg_engine, appeal_docket):
    cases, appeals, _, clock, _, revision = appeal_docket
    agenda = _court_agenda(pg_engine, clock)
    guild = court.GUILD
    decision = await court._grant_appealable_challenge(cases, clock, revision.id, key="agenda")
    number = decision.case_id
    filed = await appeals.file(guild, court.PRESIDENT, number)
    assert not (await appeals.actions(guild, court.NOMINEE, filed)).manage
    assert not (await appeals.actions(guild, court.RECORDER, filed)).manage
    assert Notice("appeal", number) not in (await agenda.load(guild, court.RECORDER)).items
    assert Notice("appeal", number) in (await agenda.load(guild, court.OBSERVER)).items
    assert (await appeals.actions(guild, court.OBSERVER, filed)).manage
    poll = await appeals.open(guild, court.OBSERVER, number, source_url="https://poll.example.test/agenda")
    vote = Notice("appeal_vote", number, poll.closes_at)
    assert vote in (await agenda.load(guild, court.PRESIDENT)).items
    assert (await appeals.actions(guild, court.PRESIDENT, poll)).vote
    assert not (await appeals.actions(guild, court.CERTIFIER, poll)).record
    clock.now = poll.closes_at
    assert vote not in (await agenda.load(guild, court.PRESIDENT)).items
    assert (await appeals.actions(guild, court.OBSERVER, poll)).record
    await appeals.record(guild, court.OBSERVER, number, round_number=1, participants=1, votes_to_cancel=1)
    assert (await appeals.actions(guild, court.OBSERVER, poll)).awaiting_signature
    assert not (await agenda.load(guild, court.OBSERVER)).items
    assert Notice("appeal", number, poll.closes_at) in (await agenda.load(guild, court.CERTIFIER)).items
    assert (await appeals.actions(guild, court.CERTIFIER, poll)).review
    extended = await appeals.confirm(guild, court.CERTIFIER, number, round_number=1)
    assert not (await appeals.actions(guild, court.CERTIFIER, poll)).review
    assert Notice("appeal_vote", number, extended.closes_at) in (await agenda.load(guild, court.PRESIDENT)).items


async def test_agenda_tracks_cases_signatures_term_expiry_and_admission(pg_engine, court_docket):
    cases, clock = court_docket
    guild = court.GUILD
    service = AgendaService(
        PostgresAgendaUnitOfWork(pg_engine), guild_id=guild, commissioners=frozenset({court.RECORDER, court.CERTIFIER}),
        reviewers=frozenset({court.RECORDER}), arbiters=frozenset(), operators=frozenset({court.OBSERVER}),
        government_enabled=True, clock=clock,
    )
    for member, office in ((court.PRESIDENT, "president"), (court.NOMINEE, "judge"), (court.DEPUTY_2, "senator")):
        data = await service.load(guild, member)
        assert data.offices == (office,)
        term, = data.mandates
        assert term.office == office
        assert term.starts_at <= term.as_of == clock.now < term.ends_at
        assert term.ends_at - term.starts_at == timedelta(days=28)
    assert (await service.load(guild, court.RECORDER)).offices == ("commission", "prosecutor", "reviewer")
    laws = LawService(PostgresLawUnitOfWork(pg_engine), guild_id=guild, clock=clock)
    draft = await court._register_law(laws, number=1, effective_at=clock.now + timedelta(hours=1))
    senator = await service.load(guild, court.DEPUTY_2)
    assert senator.offices == ("senator",)
    assert senator.items == (Notice("law", draft.id),)
    assert not (await service.load(guild, court.DEPUTY_1)).items
    await laws.confirm(guild, court.DEPUTY_2, draft.id)
    assert not (await service.load(guild, court.DEPUTY_2)).items
    case = await cases.file_civil(guild, court.PRESIDENT, respondent_user_id=court.DEPUTY_1,
                                  statement="Private evidence", idempotency_key="civil")
    assert (await service.load(guild, court.NOMINEE)).items == (Notice("case", case.id),)
    hearing = clock.now + timedelta(hours=3)
    await cases.schedule_hearing(guild, court.NOMINEE, case.id, hearing_at=hearing.isoformat(),
                                 idempotency_key="hearing")
    for member in (court.NOMINEE, court.PRESIDENT, court.DEPUTY_1):
        data = await service.load(guild, member)
        assert data.items == (Notice("hearing", case.id, hearing),)
        assert data.diagnostics is None and "Private evidence" not in str(data)
    operator = await service.load(guild, court.OBSERVER)
    assert not operator.items and operator.diagnostics.commissioners == 2
    assert operator.diagnostics.open_cases == 1 and operator.diagnostics.judge_appointed
    assert not (await service.load(guild, court.RECORDER)).items
    clock.now = hearing + timedelta(minutes=5)
    decision = await cases.decide_merits(
        guild, court.NOMINEE, case.id, outcome=court.MeritsOutcome.GRANTED, reason="Decision",
        idempotency_key="court-decision",
    )
    for member in (court.PRESIDENT, court.DEPUTY_1):
        assert (await service.load(guild, member)).items == (
            Notice("appeal_deadline", case.id, decision.decided_at + timedelta(hours=24)),)
    assert not (await service.load(guild, court.NOMINEE)).items
    clock.now += timedelta(hours=24, seconds=1)
    assert not (await service.load(guild, court.DEPUTY_1)).items
    admission = AdmissionService(PostgresAdmissionUnitOfWork(pg_engine), guild_id=guild)
    await admission.set_allowed(guild, court.OBSERVER, administrator=True, target_user_id=court.PRESIDENT,
                                allowed=False, reason="No longer admitted")
    assert await service.load(guild, court.PRESIDENT) == Agenda(access_revoked=True)
    clock.now += timedelta(days=30)
    assert (await service.load(guild, court.NOMINEE)) == Agenda(registered=True)


async def test_agenda_tracks_order_owner_and_independent_arbitration(pg_engine):
    guild = market.GUILD
    _, _, service = await market._setup(pg_engine)
    admission = AdmissionService(PostgresAdmissionUnitOfWork(pg_engine), guild_id=guild)
    await admission.initialize((market.SELLER, market.BUYER, market.ARBITER, market.OTHER_ARBITER))
    agenda = AgendaService(
        PostgresAgendaUnitOfWork(pg_engine), guild_id=guild, commissioners=frozenset(), reviewers=frozenset(),
        arbiters=frozenset({market.BUYER, market.ARBITER}), operators=frozenset({market.OTHER_ARBITER}),
        government_enabled=False, clock=lambda: market.NOW,
    )
    order = await market._order(service, await market._offer(service, await market._company(service)), "one")
    assert (await agenda.load(guild, market.SELLER)).items == (Notice("deliver", order.id, order.deadline),)
    assert not (await agenda.load(guild, market.BUYER)).items
    await service.deliver_order(guild, market.SELLER, order.id)
    assert (await agenda.load(guild, market.BUYER)).items == (Notice("accept", order.id, order.deadline),)
    await service.dispute_order(guild, market.BUYER, order.id, reason="Wrong design")
    assert not (await agenda.load(guild, market.BUYER)).items
    assert (await agenda.load(guild, market.ARBITER)).items == (Notice("order_dispute", order.id, order.deadline),)
    diagnostic = (await agenda.load(guild, market.OTHER_ARBITER)).diagnostics
    assert diagnostic.disputes == 1 and diagnostic.arbiters == 2
    await service.resolve_order(guild, market.ARBITER, order.id, settle=False, reason="Reversed")
    assert not (await agenda.load(guild, market.ARBITER)).items


async def test_company_job_moves_from_worker_to_owner_and_overdue_arbitration(pg_engine, scenario):
    guild = work.GUILD
    admission = AdmissionService(PostgresAdmissionUnitOfWork(pg_engine), guild_id=guild)
    await admission.initialize((work.EMPLOYER, work.WORKER, work.ARBITER, work.OUTSIDER))
    clock = court.Clock(now=work.NOW)
    agenda = AgendaService(
        PostgresAgendaUnitOfWork(pg_engine), guild_id=guild, commissioners=frozenset(), reviewers=frozenset(),
        arbiters=frozenset({work.EMPLOYER, work.ARBITER}), operators=frozenset({work.OUTSIDER}),
        government_enabled=False, clock=clock,
    )
    job = await work._publish(scenario, key="agenda-job")
    jobs = scenario.jobs()
    await jobs.claim_job(guild, work.WORKER, job.id)
    assert (await agenda.load(guild, work.WORKER)).items == (Notice("job_submit", job.id, job.deadline),)
    await jobs.submit_job(guild, work.WORKER, job.id, evidence="Private proof")
    assert not (await agenda.load(guild, work.ARBITER)).items
    clock.now = job.deadline
    assert (await agenda.load(guild, work.EMPLOYER)).items == (Notice("job_accept", job.id, job.deadline),)
    assert (await agenda.load(guild, work.ARBITER)).items == (Notice("job_late", job.id, job.deadline),)
    outsider = await agenda.load(guild, work.OUTSIDER)
    assert not outsider.items and outsider.diagnostics.overdue_jobs == 1
    await scenario.jobs(now=job.deadline).dispute_job(guild, work.ARBITER, job.id, reason="Overdue")
    assert (await agenda.load(guild, work.ARBITER)).items == (Notice("job_dispute", job.id, job.deadline),)
    assert not (await agenda.load(guild, work.EMPLOYER)).items
