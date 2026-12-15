import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from civitas.app.admission import AdmissionService
from civitas.app.city import CityService, CityError, Section, Draft
from civitas.app.treasury import TreasuryError, TreasuryErrorReason, TreasuryRules, TreasuryService
from civitas.app.wallet import WalletFunding
from civitas.domain.government import OfficeKind
from civitas.domain.jobs import BudgetCaps
from civitas.domain.treasury import ContractStatus, Project
from civitas.infrastructure.db.admission import PostgresAdmissionUnitOfWork
from civitas.infrastructure.db.city import CityUnitOfWork
from civitas.infrastructure.db.agenda import PostgresAgendaUnitOfWork
import test_government_postgres as gov

pytestmark = pytest.mark.asyncio
G, AUTHOR, EDITOR, READER = gov.GUILD, gov.RECORDER, gov.REVIEWER, gov.ORDINARY


async def setup(engine):
    uow, government, clock = await gov._setup(engine)
    admission = AdmissionService(PostgresAdmissionUnitOfWork(engine), guild_id=G)
    await admission.initialize((AUTHOR, EDITOR, READER, gov.WINNER, gov.RUNNER_UP))
    city = CityService(CityUnitOfWork(engine), guild_id=G, operators={EDITOR}, elected=True, clock=clock)
    return uow, government, clock, admission, city


async def test_newspaper_visibility_and_replay(pg_engine):
    *_, admission, city = await setup(pg_engine)
    draft = Draft(Section.SATIRE, "Бобры захватили парк", "Интервью с мэром", Project.PARK)
    first, second = await asyncio.gather(*(city.publish(G, AUTHOR, draft, "item") for _ in range(2)))
    assert first == second
    assert await city.page(G, READER) == ((first,), False)
    with pytest.raises(CityError, match="denied"):
        await city.withdraw(G, READER, first.id)
    await city.withdraw(G, EDITOR, first.id)
    assert await city.page(G, READER) == ((), False)
    with pytest.raises(CityError, match="missing"):
        await city.publish(G, AUTHOR, draft, "item")
    article = await city.publish(G, AUTHOR, draft, "another")
    await city.withdraw(G, AUTHOR, article.id)
    await admission.set_allowed(G, EDITOR, administrator=True, target_user_id=AUTHOR, allowed=False, reason="test")
    with pytest.raises(CityError, match="denied"):
        await city.publish(G, AUTHOR, draft, "after")
    with pytest.raises(CityError, match="denied"):
        await city.page(G+1, READER)


@pytest.mark.parametrize("project", [Project.PARK, Project.LIGHTHOUSE, Project.MUSEUM])
async def test_project_lifecycle_and_one_site_per_building(pg_engine, project):
    uow, government, clock, admission, city = await setup(pg_engine)
    election = await gov._open(government, key="city-president")
    senate = await government.open_election(
        G, AUTHOR, office=OfficeKind.PARLIAMENT, candidate_user_ids=(gov.RUNNER_UP, READER),
        reason="Elect Senate", idempotency_key="city-senate")
    clock.now = election.closes_at
    await gov._record(government, election, {gov.WINNER: 2, gov.RUNNER_UP: 1})
    await gov._certify(government, election)
    await gov._record(government, senate, {gov.RUNNER_UP: 2, READER: 1}, source_url="https://poll.example.test/senate")
    await gov._certify(government, senate)
    async with uow() as repo:
        await WalletFunding(starter_grant=250, treasury_genesis=1000).initialize_guild(repo, election.guild_id)

    treasury = TreasuryService(uow, guild_id=G, authorize=admission.authorize, initiator_user_ids=(), approver_user_ids=(),
                               rules=TreasuryRules(caps=BudgetCaps(800, 300, 100), contracts_weekly_limit=250),
                               elected_authority=True, clock=clock)
    assert (await city.city(G, gov.WINNER)).president
    assert (await city.city(G, READER)).senator
    await treasury.activate_budget(G, READER, reason="Activate")
    data = dict(recipient_user_id=AUTHOR, title="Park", terms="Plan trees", amount=50,
                deadline=clock.now+timedelta(days=1), reason="Plant trees", project=project)
    with pytest.raises(TreasuryError, match=TreasuryErrorReason.INITIATOR_REQUIRED):
        await treasury.propose_contract(G, READER, **data, idempotency_key="bad")

    async def offer(key):
        return await treasury.propose_contract(G, gov.WINNER, **data, idempotency_key=key)

    outcomes = await asyncio.gather(offer("a"), offer("b"), return_exceptions=True)
    error, = [v for v in outcomes if isinstance(v, TreasuryError)]
    assert error.reason == TreasuryErrorReason.PROJECT_UNAVAILABLE
    original, = [v for v in outcomes if not isinstance(v, Exception)]
    await treasury.cancel_contract(G, READER, original.id, reason="New brief")
    assert not (await city.city(G, AUTHOR)).sites
    site = await offer("c")
    assert site == await offer("c")
    await treasury.reserve_contract(G, READER, site.id, reason="Approved")
    assert (await city.city(G, AUTHOR)).sites[0].status == ContractStatus.RESERVED
    await treasury.submit_contract(G, AUTHOR, site.id, evidence="Private")
    await treasury.pay_contract(G, READER, site.id, reason="Inspected")
    with pytest.raises(TreasuryError, match=TreasuryErrorReason.PROJECT_UNAVAILABLE):
        await offer("d")
    async with PostgresAgendaUnitOfWork(pg_engine)() as repo:
        finished, = await repo.public_sites(election.guild_id)
        assert finished.status == ContractStatus.PAID and finished.opened == clock.now
        assert not hasattr(finished, "evidence")
    story = await city.publish(G, AUTHOR, Draft(Section.NEWS, "Opening", "Story", project), "story")
    assert story.draft.project == project
    archive = await city.chronicle(G, READER)
    assert archive.term.president == gov.WINNER and archive.start.sites == ()
    assert archive.term.openings == (project,)
    assert archive.finish.sites == ((project, ContractStatus.PAID),)
    assert [e.kind for e in archive.events] == ["proposed", "cancelled", "proposed", "reserved", "submitted", "paid"]
    assert "Private" not in repr(archive)


async def test_presidential_archive_excludes_future_and_respects_impeachment(pg_engine):
    import test_impeachment_postgres as vote

    _, _, government, clock, first = await vote._setup(pg_engine)
    g, user = vote.GUILD, vote.ORDINARY
    admission = AdmissionService(PostgresAdmissionUnitOfWork(pg_engine), guild_id=g)
    await admission.initialize(vote.VOTERS)
    city = CityService(CityUnitOfWork(pg_engine), guild_id=g, operators=(), elected=True, clock=clock)
    letter = await city.seal(g, user, 1, "See you later", "first")
    later = await city.seal(g, user, 2, "Another term", "second")
    election = await vote._open_president(government, key="successor")
    await vote._elect(government, clock, election, tallies={vote.PRESIDENT: 1, vote.SUCCESSOR: 4})
    (term,), more = await city.presidencies(g, user)
    assert not more and term.start == first.starts_at and not term.impeached
    assert (await city.capsule(g, user, letter)).elapsed == 0
    with pytest.raises(CityError, match="term_missing"):
        await city.chronicle(g, user, term.id+1)
    clock.now += timedelta(minutes=1)
    motion = await government.open_impeachment(g, vote.RECORDER, idempotency_key="motion")
    await vote._record_impeachment(government, motion.id)
    await vote._confirm_impeachment(government, motion.id)
    cutoff = clock.now
    assert (await city.capsule(g, user, letter)).body is None
    clock.now = first.ends_at
    opened = await city.capsule(g, vote.SUCCESSOR, letter)
    assert opened.opened_at == clock.now and opened.body == "See you later"
    waiting = await city.capsule(g, user, later)
    assert waiting.elapsed == 1 and waiting.body is None
    assert all(row.body is None for row in (await city.capsules(g, user))[0])
    (second, previous), more = await city.presidencies(g, user)
    assert previous.impeached and previous.end == cutoff < second.start
    assert (await city.chronicle(g, user, term.id)).as_of == cutoff
    assert (await city.chronicle(g, user)).term.president == vote.SUCCESSOR
    with pytest.raises(CityError, match="denied"):
        await city.chronicle(g+1, user)
    await admission.set_allowed(g, vote.RECORDER, administrator=True, target_user_id=user, allowed=False, reason="off")
    with pytest.raises(CityError, match="denied"):
        await city.presidencies(g, user)
    with pytest.raises(CityError, match="denied"):
        await city.chronicle(g, user, term.id)
    with pytest.raises(CityError, match="denied"):
        await city.capsule(g, user, letter)


async def test_time_capsules_are_immutable_scoped_and_replay_safe(pg_engine):
    from sqlalchemy import text

    _, government, clock, _, city = await setup(pg_engine)
    for wait, body in ((0, "hello"), (True, "hi"), (4, "hi"), (1, "  "), (1, "x"*601)):
        with pytest.raises(CityError, match="capsule_invalid"):
            await city.seal(G, AUTHOR, wait, body, "bad")
    with pytest.raises(CityError, match="denied"):
        await city.seal(G+1, AUTHOR, 1, "hello", "key")
    a, b = await asyncio.gather(*(city.seal(G, AUTHOR, 1, "Secret", "key") for _ in range(2)))
    assert a == b
    with pytest.raises(CityError, match="capsule_missing"):
        await city.seal(G, AUTHOR, 1, "Changed", "key")
    assert (await city.capsule(G, EDITOR, a)).body is None
    assert (await city.capsule(G, AUTHOR, a)).body is None
    with pytest.raises(IntegrityError):
        async with pg_engine.begin() as conn:
            await conn.execute(text("UPDATE time_capsules SET body='changed'"))
    with pytest.raises(CityError, match="denied"):
        await city.withdraw_capsule(G, READER, a)
    await city.withdraw_capsule(G, AUTHOR, a)
    with pytest.raises(CityError, match="capsule_missing"):
        await city.seal(G, AUTHOR, 1, "Secret", "key")
    election = await gov._open(government, key="capsule-election")
    clock.now = election.closes_at
    await gov._record(government, election, {gov.WINNER: 2, gov.RUNNER_UP: 1})
    await gov._certify(government, election)
    with pytest.raises(CityError, match="capsule_missing"):
        await city.capsule(G, READER, a)
    second = await city.seal(G, AUTHOR, 1, "Moderate", "next")
    await city.withdraw_capsule(G, EDITOR, second)
    assert await city.capsules(G, READER) == ((), False)
    async with pg_engine.begin() as conn:
        assert await conn.scalar(text("SELECT count(body) FROM time_capsules")) == 0


async def test_chronicle_migration_preserves_publications(pg_engine):
    *_, city = await setup(pg_engine)

    def migrate(connection, upgrade):
        config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        config.attributes["connection"] = connection
        if upgrade:
            command.upgrade(config, "head")
        else:
            command.downgrade(config, "0048_districts")

    old = await city.publish(G, AUTHOR, Draft(Section.NEWS, "Park", "A", Project.PARK), "old")
    async with pg_engine.begin() as conn:
        await conn.run_sync(migrate, False)
        await conn.run_sync(migrate, True)
    assert await city.read(G, READER, old.id) == old
    new = await city.publish(G, AUTHOR, Draft(Section.NEWS, "Gallery", "B", Project.GALLERY), "new")
    with pytest.raises(IntegrityError):
        async with pg_engine.begin() as conn:
            await conn.run_sync(migrate, False)
    assert await city.read(G, READER, new.id) == new


async def test_time_capsule_before_first_president_counts_reelection_once(pg_engine):
    _, government, clock, _, city = await setup(pg_engine)
    letter = await city.seal(G, AUTHOR, 2, "Two inaugurations", "first")
    for n in (1, 2):
        election = await gov._open(government, key=f"term-{n}")
        clock.now = election.closes_at
        await gov._record(government, election, {gov.WINNER: 2, gov.RUNNER_UP: 1},
                          source_url=f"https://poll.example.test/term-{n}")
        await gov._certify(government, election)
        if n == 1:
            first, = await government.list_offices(G, READER)
        current = await city.capsule(G, READER, letter)
        assert current.elapsed == 1 and current.body is None
    clock.now = first.ends_at
    restarted = CityService(CityUnitOfWork(pg_engine), guild_id=G, operators=(), elected=True, clock=clock,
                            capsule_terms=(1,))
    opened = await restarted.capsule(G, READER, letter)
    assert opened.body == "Two inaugurations" and opened.opened_at == first.ends_at
    terms, more = await restarted.presidencies(G, READER)
    assert len(terms) == 2 and not more and terms[0].president == terms[1].president
    with pytest.raises(CityError, match="capsule_invalid"):
        await restarted.seal(G, AUTHOR, 2, "New", "new")
