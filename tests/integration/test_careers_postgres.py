import asyncio
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from civitas.app.admission import AdmissionService
from civitas.app.career_library import PROFESSIONS
from civitas.app.careers import CareerError, CareerService, DAY, Terms, weekly_cost
from civitas.app.wallet import WalletFunding
from civitas.domain.ledger import AccountKind, LedgerError
from civitas.infrastructure.db.admission import PostgresAdmissionUnitOfWork
from civitas.infrastructure.db.careers import CareerUnitOfWork
from civitas.infrastructure.db.reports import PostgresReportUnitOfWork
import test_npc_jobs_postgres as npc

pytestmark = pytest.mark.asyncio
G = npc.GUILD
A, B = npc.WORKERS[:2]
ADMIN = 999


async def setup(engine, genesis=8000):
    uow, _, _, _ = await npc._setup(engine, treasury_genesis=genesis)
    admission = AdmissionService(PostgresAdmissionUnitOfWork(engine), guild_id=G)
    await admission.initialize(npc.WORKERS)
    async with uow() as repo:
        actor, = await repo.get_citizens(G, (A,))
        await WalletFunding(starter_grant=250, treasury_genesis=genesis).fund_registered_citizen(repo, actor)
    clock = SimpleNamespace(now=npc.NOW)
    service = CareerService(CareerUnitOfWork(engine), guild_id=G, operators={ADMIN}, rules=npc.RULES,
                            contract_cap=250, clock=lambda: clock.now)
    await service.initialize()
    return service, clock, admission


async def test_training_payroll_and_budget(pg_engine):
    service, clock, _ = await setup(pg_engine)
    catalog = await service.catalog(G, A)
    assert weekly_cost(catalog.positions) == 238
    position = catalog.positions[-1]
    assert position.price == 110
    with pytest.raises(LedgerError):
        await service.hire(G, B, position, catalog.revision, "empty")
    await asyncio.gather(*(service.hire(G, A, position, catalog.revision, "first") for _ in range(2)))
    assert not await service.pay_one(A)
    clock.now += DAY
    assert sorted(await asyncio.gather(service.pay_one(A), service.pay_one(A))) == [False, True]
    async with CareerUnitOfWork(pg_engine)() as repo:
        actor, = await repo.get_citizens(G, (A,))
        personal = await repo.ensure_account(actor.guild_id, AccountKind.PERSONAL, actor.id)
        treasury = await repo.ensure_account(actor.guild_id, AccountKind.TREASURY)
        assert await repo.get_balance(personal.id) == 149
        assert await repo.get_balance(treasury.id) == 8101
    async with PostgresReportUnitOfWork(pg_engine)() as repo:
        window = await repo.get_active_report_window(G, clock.now)
        report = await repo.read_report(G, window, as_of=clock.now+timedelta(seconds=1))
        assert any(a.code == "payroll" and a.spent == 9 for a in report.budget_articles)
    current = (await service.catalog(G, A)).current
    await service.quit(G, A, current.id)
    free = (await service.catalog(G, A)).positions[-1]
    assert free.price == 0
    await service.hire(G, A, free, catalog.revision, "again")
    with pytest.raises(CareerError, match="stale"):
        await service.quit(G, A, current.id)


async def test_last_slot_and_config_races(pg_engine):
    service, clock, admission = await setup(pg_engine)
    config = await service.catalog(G, ADMIN, admin=True)
    custom = Terms("Курьер","Courier",1,1)
    with pytest.raises(CareerError, match="denied"):
        await service.edit(G, A, config.revision, None, custom)
    with pytest.raises(CareerError, match="limit"):
        await service.edit(G, ADMIN, config.revision, None, replace(custom, daily=10))
    await service.edit(G, ADMIN, config.revision, None, custom)
    fresh = await service.catalog(G, A)
    job = fresh.positions[0]
    with pytest.raises(CareerError, match="stale"):
        await service.hire(G, A, job, config.revision, "old")
    results = await asyncio.gather(*(service.hire(G, u, job, fresh.revision, str(u)) for u in (A,B)),
                                   return_exceptions=True)
    assert sorted(str(result) for result in results) == ["None","full"]
    worker = (A,B)[results.index(None)]
    with pytest.raises(CareerError, match="limit"):
        await service.edit(G, ADMIN, fresh.revision, job.id, replace(custom, daily=100))
    await service.edit(G, ADMIN, fresh.revision, job.id, replace(custom, slots=0))
    await service.initialize()
    assert (await service.catalog(G, worker)).current.daily == 1
    await admission.set_allowed(G, ADMIN, administrator=True, target_user_id=worker, allowed=False, reason="removed")
    clock.now += DAY
    await service.tick()
    async with pg_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM career_payments")) == 0


async def test_template_rechecks_free_seat_and_fund_under_catalog_lock(pg_engine):
    service, _, _ = await setup(pg_engine)
    catalog = await service.catalog(G, ADMIN, admin=True)
    it = catalog.positions[-1]
    terms = PROFESSIONS[-1].terms
    with pytest.raises(CareerError, match="denied"):
        await service.allocate(G, A, catalog.revision, terms, it.id)
    with pytest.raises(CareerError, match="limit"):
        await service.allocate(G, ADMIN, catalog.revision, terms)
    await service.hire(G, A, it, catalog.revision, "take-it")
    with pytest.raises(CareerError, match="occupied"):
        await service.allocate(G, ADMIN, catalog.revision, terms, it.id)
    active = await service.catalog(G, A)
    assert active.current.career_id == it.id and weekly_cost(active.positions) == 238
    await service.quit(G, A, active.current.id)
    results = await asyncio.gather(*(
        service.allocate(G, ADMIN, catalog.revision, terms, it.id) for _ in range(2)
    ), return_exceptions=True)
    assert [str(r) for r in results if isinstance(r, Exception)] == ["stale"]
    fresh = await service.catalog(G, ADMIN, admin=True)
    assert fresh.find(it.id).terms.slots == 0
    assert sum(p.terms == terms for p in fresh.positions) == 1
    assert weekly_cost(fresh.positions) == 238


async def test_no_money_no_budget_spend(pg_engine):
    service, clock, _ = await setup(pg_engine, genesis=1)
    data = await service.catalog(G, A)
    await service.hire(G, A, data.positions[0], data.revision, "hire")
    clock.now += DAY
    with pytest.raises(LedgerError):
        await service.pay_one(A)
    async with pg_engine.connect() as conn:
        assert not await conn.scalar(text("SELECT sum(spent_total) FROM budget_periods"))
        assert not await conn.scalar(text("SELECT count(*) FROM career_payments"))


async def test_quit_keeps_only_completed_days_and_releases_slot(pg_engine):
    service, clock, _ = await setup(pg_engine)
    data = await service.catalog(G, A)
    await service.hire(G, A, data.positions[0], data.revision, "hire")
    clock.now += 2 * DAY + timedelta(hours=23)
    term = (await service.catalog(G, A)).current
    await service.quit(G, A, term.id)
    assert (await service.catalog(G, B)).positions[0].free == 2
    clock.now += DAY
    for _ in range(3):
        await service.tick()
    async with pg_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM career_payments")) == 2
        assert await conn.scalar(text("SELECT sum(spent_total) FROM budget_periods")) == 4


async def test_backlog_cannot_exceed_payroll_or_take_npc_budget(pg_engine):
    service, clock, _ = await setup(pg_engine)
    data = await service.catalog(G, A)
    await service.hire(G, A, data.positions[-1], data.revision, "hire")
    with pytest.raises(CareerError, match="employed"):
        await service.hire(G, A, data.positions[0], data.revision, "another")
    clock.now += 30 * DAY
    for _ in range(27):
        assert await service.pay_one(A)
    assert not await service.pay_one(A)
    async with pg_engine.connect() as conn:
        assert await conn.scalar(text("SELECT sum(spent_total) FROM budget_periods")) == 243
        assert not await conn.scalar(text("SELECT sum(spent) FROM budget_articles WHERE code='npc_work'"))
    clock.now += 7 * DAY
    assert await service.pay_one(A)
