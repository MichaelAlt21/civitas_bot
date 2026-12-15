import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from civitas.app.admission import AdmissionService
from civitas.app.city import CityService
from civitas.app.districts import DistrictError, DistrictRules, Facade
from civitas.domain.government import OfficeKind
from civitas.infrastructure.db.admission import PostgresAdmissionUnitOfWork
from civitas.infrastructure.db.agenda import PostgresAgendaUnitOfWork
from civitas.infrastructure.db.city import CityUnitOfWork
import test_city_postgres as city
import test_government_postgres as gov
import test_market_postgres as market

pytestmark = pytest.mark.asyncio


async def test_growth_distinct_customers_and_owner_design(pg_engine):
    _, _, shop = await market._setup(pg_engine)
    g, owner, buyer = market.GUILD, market.SELLER, market.BUYER
    await AdmissionService(PostgresAdmissionUnitOfWork(pg_engine), guild_id=g).initialize((owner, buyer))
    when = market.NOW + timedelta(hours=1)
    service = CityService(CityUnitOfWork(pg_engine), guild_id=g, operators=(), elected=False, clock=lambda: when)
    districts = service.districts
    firm = await market._company(shop)
    offer = await market._offer(shop, firm)
    tower, = await districts.towers(g, owner)
    assert tower.level == 1 and tower.remaining == 1
    assert (await districts.towers(g, buyer))[0].remaining is None
    with pytest.raises(DistrictError, match="denied"):
        await districts.design(g, buyer, tower, Facade.JADE, "bad")
    await districts.design(g, owner, tower, Facade.SAPPHIRE, "one")
    await districts.design(g, owner, tower, Facade.SAPPHIRE, "one")
    with pytest.raises(DistrictError, match="stale"):
        await districts.design(g, owner, tower, Facade.AMBER, "two")
    for n in range(2):
        order = await market._order(shop, offer, str(n))
        await shop.deliver_order(g, owner, order.id)
        if not n:
            assert (await districts.towers(g, owner))[0].level == 1
        await shop.accept_order(g, buyer, order.id)
    result, = await districts.towers(g, owner)
    assert (result.facade, result.level, result.remaining) == (Facade.SAPPHIRE, 2, 2)
    assert (await service.chronicle(g, buyer)).finish.districts.towers == ((Facade.SAPPHIRE, 2),)
    when = market.NOW
    archive = await service.chronicle(g, buyer)
    assert archive.term is None and [e.kind for e in archive.events] == ["tower"]
    assert archive.finish.districts.towers == ((tower.facade, 2),)
    when -= timedelta(microseconds=1)
    assert not (await service.chronicle(g, buyer)).finish.districts.towers
    async with PostgresAgendaUnitOfWork(pg_engine)() as repo:
        actor, = await repo.get_citizens(g, (buyer,))
        skyline, pending = await repo.districts(actor, False, DistrictRules())
        assert skyline.towers == ((Facade.SAPPHIRE, 2),) and not pending


async def test_honour_consent_independence_privacy_and_retirement(pg_engine):
    _, government, clock, _, service = await city.setup(pg_engine)
    g, proposer, subject = city.G, city.AUTHOR, city.EDITOR
    senator, other = gov.RUNNER_UP, city.READER
    senate = await government.open_election(
        g, proposer, office=OfficeKind.PARLIAMENT, candidate_user_ids=(senator, other),
        reason="Elect Senate", idempotency_key="district-senate")
    clock.now = senate.closes_at
    await gov._record(government, senate, {senator: 2, other: 1})
    await gov._certify(government, senate)
    d = service.districts
    with pytest.raises(DistrictError, match="subject"):
        await d.nominate(g, proposer, proposer, "Title", "Story", "self")
    number = await d.nominate(g, senator, subject, "Title", "Story", "first")
    assert await d.nominate(g, senator, subject, "Title", "Story", "first") == number
    with pytest.raises(DistrictError, match="taken"):
        await d.nominate(g, proposer, subject, "Other", "Story", "second")
    assert not await d.gallery(g, other, pending=True)
    with pytest.raises(DistrictError, match="missing"):
        await d.plaque(g, other, number)
    with pytest.raises(DistrictError, match="denied"):
        await d.decide(g, other, number, "approve", "proposed")
    await d.decide(g, subject, number, "consent", "proposed")
    assert not await d.gallery(g, proposer, pending=True)
    with pytest.raises(DistrictError, match="denied"):
        await d.decide(g, senator, number, "approve", "review")
    async with PostgresAgendaUnitOfWork(pg_engine)() as repo:
        actor, = await repo.get_citizens(g, (other,))
        summary, queue = await repo.districts(actor, True, DistrictRules())
        assert queue == [("monument_review", number)] and summary.monuments == 0
    with pytest.raises(IntegrityError):
        async with pg_engine.begin() as conn:
            await conn.execute(text("UPDATE monuments SET title='changed' WHERE id=:id"), {"id": number})
    race = await asyncio.gather(*(d.decide(g, other, number, "approve", "review") for _ in range(2)),
                                return_exceptions=True)
    assert sorted(map(str, race)) == ["None", "stale"]
    assert (await d.gallery(g, proposer))[0].opened == clock.now
    archive = await service.chronicle(g, proposer)
    assert archive.finish.districts.monuments == 1 and "Story" not in repr(archive)
    with pytest.raises(DistrictError, match="denied"):
        await d.decide(g, senator, number, "retire", "open")
    await d.decide(g, subject, number, "retire", "open")
    archive = await service.chronicle(g, proposer)
    assert archive.finish.districts.monuments == 0
    assert [e.kind for e in archive.events] == ["monument", "retired"]
    assert not await d.gallery(g, proposer)
    number = await d.nominate(g, proposer, subject, "Again", "Story", "three")
    await d.decide(g, subject, number, "consent", "proposed")
    clock.now += timedelta(days=30)
    with pytest.raises(DistrictError, match="denied"):
        await d.decide(g, other, number, "approve", "review")
    await d.decide(g, subject, number, "decline", "review")
