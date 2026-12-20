import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text

import test_market_postgres as market
import test_private_jobs_postgres as private
from test_private_jobs_postgres import scenario
from civitas.domain.ledger import LedgerError
import test_court_postgres as court
from test_court_postgres import elected_offices, court_docket
from test_npc_jobs_postgres import RULES
from civitas.app.careers import CareerService, CareerError
from civitas.app.wallet import WalletFunding
from civitas.domain.reports import ReportWindow, TreasuryReport
from civitas.infrastructure.db.careers import CareerUnitOfWork
from civitas.infrastructure.db.reports import PostgresReportUnitOfWork
from test_market_postgres import GUILD as G, SELLER as S, BUYER as B, ARBITER as A, OTHER_ARBITER as C
from civitas.app.exchange import ExchangeService, DiceError
from civitas.app.dice import DiceRules
from civitas.app.profile import ProfileService
from civitas.infrastructure.db.exchange import ExchangeUnitOfWork
from civitas.infrastructure.db.receipts import PostgresReceiptUnitOfWork

pytestmark = pytest.mark.asyncio


async def setup(engine):
    _, citizens, service = await market._setup(engine)
    await market._company(service)
    clock = SimpleNamespace(now=market.NOW)
    exchange = ExchangeService(ExchangeUnitOfWork(engine), guild_id=G, operators={99},
                               clock=lambda: clock.now, die=lambda: 20)
    exchange.rules = DiceRules(rewards=(8,16,24,40), drop_percent=(0,0))  # Legacy payout scenarios.
    profiles = ProfileService(PostgresReceiptUnitOfWork(engine), authorize=citizens.authorize)
    return exchange, clock, profiles


async def play(service, user, code, key):
    board = await service.board(G, user)
    order = next(t for t in board.orders if t.code == code)
    return await service.play(G, user, order.id, order.round_no, key, board.bonuses[order.id])


async def test_staff_split_salary_reserve_and_priority(pg_engine):
    service, clock, profiles = await setup(pg_engine)
    assert (await profiles.get_profile(G, S)).main_role() == "profile.owner"
    post = await service.publish_job(G, S, "Courier", 40, 1, "create")
    with pytest.raises(DiceError, match="funds"):
        await service.change_job(G, B, post, "poor")
    result = await play(service, S, "baths", "1")
    assert result.business == 50 and not result.personal
    hires = await asyncio.gather(*(service.change_job(G, u, post, f"hire-{u}") for u in (A,B)), return_exceptions=True)
    assert sum(isinstance(h, DiceError) for h in hires) == 1
    hired = A if isinstance(hires[0], int) else B
    assert (await profiles.get_profile(G, hired)).occupation.job_ru == "Courier"
    assert (await service.positions(G, S))[3] == 40
    assert (await service.board(G, S)).orders
    service.die = lambda: 1
    penalty = await play(service, S, "baths", "fine")
    assert penalty.business == -10
    assert (await play(service, S, "baths", "fine2")).business == 0
    service.die = lambda: 20
    split = await play(service, hired, "client", "client")
    assert 0 < split.personal == split.business <= 25
    clock.now += timedelta(days=1)
    await asyncio.gather(service.tick(), service.tick())
    assert not (await profiles.get_profile(G, hired)).occupation.job_ru
    async with pg_engine.connect() as connection:
        assert await connection.scalar(text("SELECT count(*) FROM staff_payments")) == 1
        assert await connection.scalar(text("SELECT sum(delta) FROM ledger_entries")) == 0
        assert await connection.scalar(text("SELECT end_reason FROM staff_terms")) == "funds"


async def test_energy_operator_and_replay(pg_engine):
    service, clock, _ = await setup(pg_engine)
    board = await service.board(G, B)
    with pytest.raises(DiceError):
        await service.operator(G, B, "bad", everyone=True)
    with pytest.raises(DiceError):
        await service.operator(G+1, 99, "bad", member=B)
    await service.operator(G, 99, "manual", code="cat", tier=3)
    assert len((await service.board(G, B)).orders) == len(board.orders)+1
    r, replay = await asyncio.gather(*(play(service, B, "cat", "same") for _ in range(2)))
    assert r.id == replay.id and r.personal == 50
    for i in range(4):
        await play(service, B, "cat", str(i))
    with pytest.raises(DiceError, match="empty"):
        await play(service, B, "cat", "six")
    clock.now += timedelta(minutes=46)
    assert (await service.board(G, B)).energy.left == 1
    await service.operator(G, 99, "reset", member=B)
    await play(service, B, "cat", "again")
    await service.operator(G, 99, "reset", member=B)
    assert (await service.board(G, B)).energy.left == 4
    await service.operator(G, 99, "reset-all", everyone=True)
    assert (await service.board(G, B)).energy.left == 5
    clock.now += timedelta(hours=1)
    assert not set(d.id for d in board.orders) & set(d.id for d in (await service.board(G,B)).orders)


async def test_group_wait_leave_solo_and_critical(pg_engine):
    service, _, _ = await setup(pg_engine)
    await service.operator(G,99,"manual",code="cat",tier=1)
    assert not await play(service, A, "airship", "wait")
    assert await play(service, A, "cat", "solo")
    task = next(d for d in (await service.board(G,A)).orders if d.code == "airship")
    await service.leave(G, A, task.id, task.round_no)
    for user in (S,B,C):
        assert not await play(service, user, "airship", str(user))
    service.die = iter([1,20,20,1]).__next__
    result = await play(service, A, "airship", "finish")
    assert result.personal == 12 and result.won and not result.passed and result.successes == 2
    for user in (S,B,C,A):
        current = await service.board(G, user)
        assert current.energy.left == (3 if user == A else 4)
        assert current.last.won and current.last.order_id == task.id
        assert not any(d.waiting for d in current.orders)


async def test_external_flow_reporting_and_partial_penalty(pg_engine):
    service, clock, _ = await setup(pg_engine)
    now = clock.now
    window = ReportWindow(now.date(), now, now+timedelta(days=7))
    async with PostgresReportUnitOfWork(pg_engine)() as repo:
        baseline = await repo.read_report(G, window, as_of=now+timedelta(hours=1))
    await play(service, S, "baths", "issue")
    service.die = lambda: 1
    await play(service, S, "baths", "burn")
    async with PostgresReportUnitOfWork(pg_engine)() as repo:
        report = await repo.read_report(G, window, as_of=now+timedelta(hours=1))
    assert report.exchange_issued == 50 and report.exchange_removed == 10
    assert report.closing_balance == baseline.closing_balance
    assert report.total_issued == baseline.total_issued + 40
    assert TreasuryReport.from_payload(report.to_payload()) == report


async def test_concurrent_hires_and_multi_room_exit(pg_engine):
    service, clock, profiles = await setup(pg_engine)
    careers = CareerService(CareerUnitOfWork(pg_engine), guild_id=G, operators={99}, rules=RULES,
                            contract_cap=250, clock=lambda: clock.now)
    await careers.initialize()
    await play(service, S, "baths", "issue")
    post = await service.publish_job(G, S, "Pilot", 3, 2, "company")
    catalog = await careers.catalog(G, A)
    result = await asyncio.gather(service.change_job(G,A,post,"private"),
                                  careers.hire(G,A,catalog.positions[0],catalog.revision,"public"),
                                  return_exceptions=True)
    assert sum(isinstance(r, (DiceError,CareerError)) for r in result) == 1
    assert (await profiles.get_profile(G,A)).occupation.job_ru in {"Pilot", "Грузчик"}
    await service.operator(G,99,"manual",code="cat",tier=1)
    await play(service, B, "airship", "room1")
    await play(service, B, "band", "room2")
    current = await service.board(G,B)
    assert len([d for d in current.orders if current.actor in d.waiting]) == 2
    for i in range(5):
        await play(service, B, "cat", f"solo{i}")
    assert not any(d.waiting for d in (await service.board(G,B)).orders)


async def test_public_office_releases_employment_at_inauguration(pg_engine, court_docket):
    _, clock = court_docket
    guild = court.GUILD
    careers = CareerService(CareerUnitOfWork(pg_engine), guild_id=guild, operators={99}, rules=RULES,
                            contract_cap=250, clock=clock)
    await careers.initialize()
    profiles = ProfileService(PostgresReceiptUnitOfWork(pg_engine), authorize=lambda *_: None, clock=clock)
    for uid, role in [(court.PRESIDENT,"profile.office.president"), (court.DEPUTY_1,"profile.office.parliament"),
                      (court.NOMINEE,"desk.judge"), (court.RECORDER,"desk.prosecutor")]:
        assert (await profiles.get_profile(guild, uid)).main_role() == role
        catalog = await careers.catalog(guild, uid)
        with pytest.raises(CareerError, match="official"):
            await careers.hire(guild,uid,catalog.positions[0],catalog.revision,f"denied{uid}")
    # Replay the worker's timeline starting before the judicial appointment.
    start = clock.now
    clock.now -= timedelta(hours=49)
    async with CareerUnitOfWork(pg_engine)() as repo:
        citizen, = await repo.get_citizens(guild, (court.NOMINEE,))
        await WalletFunding(starter_grant=250, treasury_genesis=8000).fund_registered_citizen(repo, citizen)
    catalog = await careers.catalog(guild,court.NOMINEE)
    await careers.hire(guild,court.NOMINEE,catalog.positions[0],catalog.revision,"dock")
    assert (await profiles.get_profile(guild,court.NOMINEE)).occupation.job_ru == "Грузчик"
    clock.now = start + timedelta(days=2)
    for _ in range(3):
        await careers.tick()
    assert not (await profiles.get_profile(guild,court.NOMINEE)).occupation.job_ru
    async with pg_engine.connect() as connection:
        assert await connection.scalar(text("SELECT ended_at FROM career_terms")) == start
        assert await connection.scalar(text("SELECT count(*) FROM career_payments")) == 2


async def test_reserved_cash_survives_spending_and_renewal(pg_engine, scenario):
    now = SimpleNamespace(at=private.NOW)
    exchange = ExchangeService(ExchangeUnitOfWork(pg_engine), guild_id=G, operators=set(), clock=lambda: now.at)
    post = await exchange.publish_job(G, private.EMPLOYER, "Director", 60, 1, "publish")
    term = await exchange.change_job(G, private.WORKER, post, "take")
    with pytest.raises(LedgerError, match="insufficient_funds"):
        await private._publish(scenario, key="overdraft", amount=121)
    await private._publish(scenario, key="allowed", amount=60)
    now.at += timedelta(hours=25)
    await exchange.tick()
    assert (await exchange.positions(G, private.EMPLOYER))[3] == 60
    with pytest.raises(DiceError, match="denied"):
        await exchange.end(G, private.OTHER_WORKER, term, "steal")
    await exchange.change_job(G, private.EMPLOYER,post,"stop",close=True)
    assert (await exchange.positions(G, private.EMPLOYER))[3] == 60
    await exchange.end(G, private.EMPLOYER, term, "end")
    assert (await exchange.positions(G, private.EMPLOYER))[3] == 0
    async with pg_engine.connect() as connection:
        assert await connection.scalar(text("SELECT count(*) FROM staff_payments")) == 1


async def test_office_ends_staff_term_and_credits_only_complete_days(pg_engine, elected_offices):
    _, clock = elected_offices
    guild = court.GUILD
    office_time = clock.now
    clock.now -= timedelta(hours=49)
    async with CareerUnitOfWork(pg_engine)() as repo:
        citizen, = await repo.get_citizens(guild,(court.OBSERVER,))
        await WalletFunding(starter_grant=1000, treasury_genesis=8000).fund_registered_citizen(repo,citizen)
    from civitas.app.market import MarketService, MarketRules
    from civitas.infrastructure.db.market import PostgresMarketUnitOfWork
    company = MarketService(PostgresMarketUnitOfWork(pg_engine), guild_id=guild, authorize=lambda *_: None,
                            arbiter_user_ids={court.CERTIFIER}, rules=MarketRules(registration_fee=150, sales_tax_bp=1000, company_limit=1),
                            funding=WalletFunding(starter_grant=1000,treasury_genesis=8000), clock=clock)
    await company.register_company(guild,court.OBSERVER,name="Studio",activity="Art",
                                   expected_fee=150,idempotency_key="org")
    x = ExchangeService(ExchangeUnitOfWork(pg_engine),guild_id=guild,operators=set(),clock=clock,die=lambda:20,
                        rules=DiceRules(rewards=(8,16,24,40)))
    board = await x.board(guild,court.OBSERVER)
    d = next(o for o in board.orders if o.code=="baths")
    await x.play(guild,court.OBSERVER,d.id,1,"baths",board.bonuses[d.id])
    post = await x.publish_job(guild,court.OBSERVER,"Artist",10,2,"art")
    await x.change_job(guild,court.NOMINEE,post,"start")
    clock.now = office_time
    justice = court.CourtService(court.PostgresCourtUnitOfWork(pg_engine),guild_id=guild,clock=clock)
    motion = await justice.nominate(guild,court.PRESIDENT,candidate_user_id=court.NOMINEE,
                                    reason="Judge",idempotency_key="appoint")
    for senator in (court.DEPUTY_1,court.DEPUTY_2):
        await justice.approve(guild,senator,motion.id,reason="Agree")
    clock.now += timedelta(hours=26)
    await x.tick()
    async with pg_engine.connect() as connection:
        assert await connection.scalar(text("SELECT count(*) FROM staff_payments")) == 2
        assert await connection.scalar(text("SELECT ended_at FROM staff_terms")) == office_time
    assert (await x.positions(guild,court.OBSERVER))[3] == 0


async def test_rewards_progress_replay_and_monitor(pg_engine):
    service, clock, _ = await setup(pg_engine)
    service.rules = DiceRules()
    service.draw = lambda: 0
    a,b = await asyncio.gather(*(play(service,S,'baths','gold') for _ in range(2)))
    assert a.id == b.id and a.asset_id == b.asset_id and a.item == 'bathtub'
    assert a.business == 6 and a.business_progress == 2
    board = await service.board(G,S)
    order = next(d for d in board.orders if d.code == 'baths')
    assert board.bonuses[order.id]['souvenir'] == 1
    assert await service.mention(G,S,a.id)
    assert not await service.mention(G,S,a.id)
    with pytest.raises(DiceError,match='denied'):
        await service.mention(G,B,a.id)
    with pytest.raises(DiceError,match='denied'):
        await service.monitor(G,S)
    for i in range(3):
        await play(service,S,'baths',str(i))
    report = await service.monitor(G,99)
    assert report.active == 1 and report.attempts == 4 and report.trophies == 4
    assert report.net == 25 and report.categories['3'] == [4,4,25]
    clock.now += timedelta(hours=3)
    board = await service.board(G,S)
    assert not any('souvenir' in m for m in board.bonuses.values())
    async with pg_engine.connect() as conn:
        assert await conn.scalar(text('SELECT count(*) FROM assets')) == 4
        assert await conn.scalar(text('SELECT sum(delta) FROM ledger_entries')) == 0


async def test_imports_once_and_spending(pg_engine):
    service, clock, _ = await setup(pg_engine)
    before = await service.monitor(G,99)
    item = service.catalog['chair']
    a,b = await asyncio.gather(*(service.buy(G,B,'chair',item,'key') for _ in range(2)))
    assert a.asset_id == b.asset_id and a.asset_id
    with pytest.raises(DiceError):
        await service.buy(G,S,'chair',item,'key')
    with pytest.raises(DiceError):
        await service.buy(G,B,'neon',service.catalog['neon'],'tower')
    after = await service.monitor(G,99)
    assert after.supply == before.supply - item.price
    assert after.removed == after.imports == item.price
    assert after.supply == after.opening + after.issued - after.removed
    assert not (await service.market(G,B))[1]


async def test_new_group_targets_and_independent_trophy_rolls(pg_engine):
    service, clock, _ = await setup(pg_engine)
    service.rules = DiceRules()
    service.die = lambda: 9
    service.draw = iter((19, 20, 99)).__next__
    for user in (B, S):
        assert await play(service, user, "vault", f"room{user}") is None
    result = await play(service, A, "vault", "finish")
    assert result.won and result.personal == 5 and result.target == 9
    results = [(await service.board(G, u)).last for u in (B, S, A)]
    assert [r.item for r in results] == [None, None, "key"]  # The last entrant starts the round.
    assert (await service.monitor(G, 99)).trophies == 1


async def test_store_respects_payroll_and_service_expiry(pg_engine):
    from civitas.infrastructure.db.districts import tower_rows
    from sqlalchemy.ext.asyncio import AsyncSession

    service, clock, _ = await setup(pg_engine)
    await play(service, S, "baths", "cash")
    post = await service.publish_job(G,S,"Sales",10,1,"post")
    await service.change_job(G,B,post,"join")
    neon = service.catalog["neon"]
    with pytest.raises(DiceError, match="cash"):
        await service.buy(G,S,"neon",neon,"denied")
    await play(service, S, "baths", "cash2")
    purchase = await service.buy(G,S,"neon",neon,"ok")
    assert purchase.company_id and purchase.asset_id is None
    with pytest.raises(DiceError, match="active"):
        await service.buy(G,S,"neon",neon,"extra")
    assert "neon" in (await service.market(G,S))[1]
    async with AsyncSession(pg_engine) as session:
        tower, = await tower_rows(session, purchase.guild_id, before=clock.now+timedelta(seconds=1))
        assert "neon" in tower.decor
    clock.now += timedelta(hours=72)
    assert "neon" not in (await service.market(G,S))[1]
    assert (await service.monitor(G,99)).imports == neon.price


async def test_no_drop_or_posting_on_failure_and_no_forged_title(pg_engine):
    from sqlalchemy.exc import IntegrityError

    service, _, _ = await setup(pg_engine)
    service.rules = DiceRules()
    service.draw = lambda: 0
    service.die = lambda: 2
    failure = await play(service, S, "baths", "failed")
    assert not failure.won and failure.asset_id is None and not failure.transaction_id
    with pytest.raises(IntegrityError, match="Missing external receipt"):
        async with pg_engine.begin() as conn:
            await conn.execute(text('''
                INSERT INTO assets(guild_id,kind,name,purpose,price,status,issued_by_citizen_id,
                                   issue_reason,issue_key,created_at)
                SELECT guild_id,'equipment','Fake','Trophy',0,'FOR_SALE',id,'fake','external:fake',now()
                  FROM citizens ORDER BY id LIMIT 1
            '''))


async def test_external_market_survives_backup_and_replayed_clicks(pg_engine, tmp_path):
    from test_postgres_restore import restore_database

    service, clock, _ = await setup(pg_engine)
    service.rules = DiceRules()
    service.draw = lambda: 0
    reward = await play(service, S, "baths", "gold")
    chair = await service.buy(G,B,"chair",service.catalog["chair"],"item")
    async with restore_database(pg_engine, tmp_path) as restored:
        after = ExchangeService(ExchangeUnitOfWork(restored), guild_id=G, operators={99},
                                clock=lambda: clock.now, die=lambda: 20, draw=lambda: 99)
        assert (await play(after,S,"baths","gold")).asset_id == reward.asset_id
        assert (await after.buy(G,B,"chair",after.catalog["chair"],"item")).id == chair.id
        assert (await play(after,S,"baths","next")).business_progress == 4
        report = await after.monitor(G,99)
        assert report.net == 12 and report.imports == chair.price and report.trophies == 1


async def test_upgrade_retires_old_board_and_keeps_waiters_energy(pg_engine):
    from pathlib import Path
    from alembic import command
    from alembic.config import Config

    def migrate(connection, up):
        config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        config.attributes["connection"] = connection
        if up:
            command.upgrade(config, "head")
        else:
            command.downgrade(config, "0056_quick_jobs")

    async with pg_engine.begin() as conn:
        await conn.run_sync(migrate, False)
    service, clock, _ = await setup(pg_engine)
    async with pg_engine.begin() as conn:
        await conn.execute(text('''
            INSERT INTO dice_orders(guild_id,code,tier,target,reward,size,rule,opened_at,expires_at,batch)
            SELECT id,'vault',3,20,40,3,'all',now(),now()+interval '1 day','auto:old' FROM guilds
        '''))
        await conn.execute(text('''
            INSERT INTO dice_waiting SELECT d.guild_id,d.id,c.id,now()
            FROM dice_orders d JOIN citizens c ON c.guild_id=d.guild_id LIMIT 1
        '''))
        await conn.execute(text('''
            INSERT INTO dice_energy SELECT guild_id,citizen_id,3,now()+interval '10 minutes' FROM dice_waiting
        '''))
    async with pg_engine.begin() as conn:
        await conn.run_sync(migrate, True)
        assert not await conn.scalar(text("SELECT count(*) FROM dice_waiting"))
        assert await conn.scalar(text("SELECT remaining FROM dice_energy")) == 3
        assert not await conn.scalar(text("SELECT count(*) FROM dice_orders WHERE expires_at>now()"))
