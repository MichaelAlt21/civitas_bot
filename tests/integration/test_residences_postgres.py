import asyncio
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from civitas.app.admission import AdmissionService
from civitas.app.citizens import CitizenshipAccessError
from civitas.app.agenda import Notice
from civitas.app.residences import ResidenceError, ResidenceService
from civitas.domain.assets import AssetKind
from civitas.infrastructure.db.agenda import PostgresAgendaUnitOfWork
from civitas.infrastructure.db.admission import PostgresAdmissionUnitOfWork
from test_assets_postgres import BUYER, GUILD, NOW, OTHER, STAFF, _setup

pytestmark = pytest.mark.asyncio


async def purchase(assets, kind, name, user=BUYER):
    obj = await assets.issue_asset(GUILD, STAFF, kind=kind, name=name, purpose="Test exhibit", price=15,
                                   reason="approved", idempotency_key="issue-" + name)
    quote = await assets.quote_asset(GUILD, user, obj.id)
    await assets.buy_asset(GUILD, user, quote, idempotency_key="buy-" + name)
    return obj.id


async def sell(assets, item, buyer, key):
    offer = await assets.create_resale_offer(GUILD, BUYER, asset_id=item, buyer_user_id=buyer,
                                             price=50, idempotency_key=key)
    await assets.buy_resale(GUILD, buyer, offer.id)


async def test_private_invitation_and_resale_cleanup(pg_engine):
    _, citizens, assets, _ = await _setup(pg_engine, resale_tax_bp=200)
    homes = assets.homes
    home = await purchase(assets, AssetKind.HOUSING, "Loft")
    exhibit = await purchase(assets, AssetKind.EQUIPMENT, "Gramophone")
    second = await purchase(assets, AssetKind.TOOLS, "Spare")
    assert not await homes.addresses(GUILD, OTHER)
    with pytest.raises(ResidenceError, match="denied"):
        await homes.visit(GUILD, OTHER, home)
    rev = (await homes.visit(GUILD, BUYER, home)).revision
    await homes.style(GUILD, BUYER, home, rev, "jade")
    with pytest.raises(ResidenceError, match="stale"):
        await homes.furnish(GUILD, BUYER, home, rev, 1, exhibit)
    rev = (await homes.visit(GUILD, BUYER, home)).revision
    await homes.furnish(GUILD, BUYER, home, rev, 1, exhibit)
    rev = (await homes.visit(GUILD, BUYER, home)).revision
    with pytest.raises(ResidenceError, match="guest_invalid"):
        await homes.invite(GUILD, BUYER, home, rev, BUYER)
    await homes.invite(GUILD, BUYER, home, rev, OTHER)
    assert (await homes.addresses(GUILD, OTHER))[0].owner == BUYER
    guest = await citizens.get_profile(GUILD, OTHER)
    async with PostgresAgendaUnitOfWork(pg_engine)() as repo:
        assert Notice("visit", home) in await repo.assignments(guest, NOW, set())
    room = await homes.visit(GUILD, OTHER, home)
    assert room.theme == "jade" and room.display[0].id == exhibit
    assert not room.inventory and not room.guests
    assert {p.id for p in await homes.collection(GUILD, BUYER)} == {exhibit, second}
    assert not await homes.collection(GUILD, OTHER)
    async with PostgresAgendaUnitOfWork(pg_engine)() as repo:
        assert Notice("visit", home) not in await repo.assignments(guest, NOW, set())
    with pytest.raises(ResidenceError, match="denied"):
        await homes.visit(GUILD, OTHER, home, inventory=True)
    with pytest.raises(ResidenceError, match="denied"):
        await homes.furnish(GUILD, OTHER, home, room.revision, 1, None)
    await homes.remove(GUILD, BUYER, home, room.revision, OTHER)
    with pytest.raises(ResidenceError, match="denied"):
        await homes.visit(GUILD, OTHER, home)
    rev = (await homes.visit(GUILD, BUYER, home)).revision
    await homes.invite(GUILD, BUYER, home, rev, OTHER)
    await sell(assets, exhibit, OTHER, "sell-item")
    assert not (await homes.visit(GUILD, OTHER, home)).display
    owner = await homes.visit(GUILD, BUYER, home, guests=True)
    assert owner.guests == (OTHER,)
    await homes.furnish(GUILD, BUYER, home, owner.revision, 3, second)
    await sell(assets, home, STAFF, "sell-home")
    assert not await homes.addresses(GUILD, OTHER)
    assert not await homes.addresses(GUILD, BUYER)
    fresh = await homes.visit(GUILD, STAFF, home, guests=True)
    assert fresh.theme == "amber" and not fresh.guests and not fresh.display
    assert [a.id for a in await assets.list_owned_assets(GUILD, BUYER)] == [second]
    new_home = await purchase(assets, AssetKind.HOUSING, "House", OTHER)
    inventory = (await homes.visit(GUILD, OTHER, new_home, inventory=True)).inventory
    assert inventory[0].id == exhibit and inventory[0].transfers == 1


async def test_display_contention_and_guest_exit(pg_engine):
    _, _, assets, _ = await _setup(pg_engine)
    homes = assets.homes
    rooms = [await purchase(assets, AssetKind.HOUSING, name) for name in ("A", "B")]
    item = await purchase(assets, AssetKind.TOOLS, "Map")
    foreign = await purchase(assets, AssetKind.EQUIPMENT, "Photo", OTHER)
    views = [await homes.visit(GUILD, BUYER, h) for h in rooms]
    for invalid in (foreign, rooms[1]):
        with pytest.raises(ResidenceError, match="piece_missing"):
            await homes.furnish(GUILD, BUYER, rooms[0], views[0].revision, 2, invalid)
    races = await asyncio.gather(*(homes.furnish(GUILD, BUYER, r.address.id, r.revision, 2, item)
                                   for r in views), return_exceptions=True)
    assert sorted(map(str, races)) == ["None", "elsewhere"]
    home = rooms[races.index(None)]
    rev = (await homes.visit(GUILD, BUYER, home)).revision
    await homes.furnish(GUILD, BUYER, home, rev, 1, item)
    updated = await homes.visit(GUILD, BUYER, home)
    assert [p.slot for p in updated.display] == [1]
    await homes.furnish(GUILD, BUYER, home, updated.revision, 1, None)
    empty = await homes.visit(GUILD, BUYER, home)
    assert not empty.display
    await homes.invite(GUILD, BUYER, home, empty.revision, STAFF)
    guest = await homes.visit(GUILD, STAFF, home)
    await homes.remove(GUILD, STAFF, home, guest.revision, STAFF)
    assert not await homes.addresses(GUILD, STAFF)


async def test_existing_personal_housing_and_live_admission(pg_engine):
    def migrate(connection, old):
        config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        config.attributes["connection"] = connection
        if old:
            command.downgrade(config, "0051_festivals")
        else:
            command.upgrade(config, "head")

    async with pg_engine.begin() as conn:
        await conn.run_sync(migrate, True)
    uow, citizens, assets, _ = await _setup(pg_engine)
    home = await purchase(assets, AssetKind.HOUSING, "Historic")
    async with pg_engine.begin() as conn:
        await conn.run_sync(migrate, False)
    admission = AdmissionService(PostgresAdmissionUnitOfWork(pg_engine), guild_id=GUILD)
    await admission.initialize([BUYER, OTHER])
    homes = ResidenceService(uow, GUILD, citizens.authorize, persisted=True)
    initial = await homes.visit(GUILD, BUYER, home)
    assert initial.theme == "amber" and initial.address.mine
    await homes.invite(GUILD, BUYER, home, initial.revision, OTHER)
    await admission.set_allowed(GUILD, STAFF, administrator=True, target_user_id=OTHER,
                                allowed=False, reason="departed")
    with pytest.raises(CitizenshipAccessError):
        await homes.visit(GUILD, OTHER, home)
    owner = await homes.visit(GUILD, BUYER, home, guests=True)
    await homes.remove(GUILD, BUYER, home, owner.revision, OTHER)
    assert not (await homes.visit(GUILD, BUYER, home, guests=True)).guests


async def test_earned_trophy_can_move_from_room_to_another_owner(pg_engine):
    from civitas.app.exchange import ExchangeService
    from civitas.infrastructure.db.exchange import ExchangeUnitOfWork

    _, _, assets, _ = await _setup(pg_engine, resale_tax_bp=200)
    home = await purchase(assets, AssetKind.HOUSING, "Garden")
    service = ExchangeService(ExchangeUnitOfWork(pg_engine), guild_id=GUILD, operators={STAFF},
                              clock=lambda: NOW, die=lambda: 20, draw=lambda: 0)
    await service.operator(GUILD, STAFF, "manual", code="cat", tier=2)
    board = await service.board(GUILD, BUYER)
    task = next(t for t in board.orders if t.batch.startswith("manual:"))
    result = await service.play(GUILD, BUYER, task.id, task.round_no, "win", board.bonuses[task.id])
    assert result.item == "cat"
    homes = assets.homes
    rev = (await homes.visit(GUILD, BUYER, home)).revision
    await homes.furnish(GUILD, BUYER, home, rev, 1, result.asset_id)
    assert (await homes.visit(GUILD, BUYER, home)).display[0].id == result.asset_id
    await sell(assets, result.asset_id, OTHER, "resell")
    assert not (await homes.visit(GUILD, BUYER, home)).display
    assert (await homes.collection(GUILD, OTHER))[0].id == result.asset_id
    assert not await homes.collection(GUILD, BUYER)


async def test_market_compares_same_property_between_weeks(pg_engine):
    from datetime import timedelta
    from civitas.app.assets import AssetService
    from civitas.app.exchange import ExchangeService
    from civitas.infrastructure.db.exchange import ExchangeUnitOfWork

    uow, citizens, assets, funding = await _setup(pg_engine, resale_tax_bp=200)
    item = await purchase(assets, AssetKind.EQUIPMENT, "Clock")
    await sell(assets, item, OTHER, "first")
    second = NOW + timedelta(days=8)
    latest = AssetService(uow, guild_id=GUILD, authorize=citizens.authorize, staff_user_ids={STAFF},
                          funding=funding, clock=lambda: second, resale_tax_bp=200)
    service = ExchangeService(ExchangeUnitOfWork(pg_engine), guild_id=GUILD, operators={STAFF},
                              clock=lambda: second)
    assert (await service.monitor(GUILD, STAFF)).price_change is None
    offer = await latest.create_resale_offer(GUILD, OTHER, asset_id=item, buyer_user_id=BUYER,
                                             price=60, idempotency_key="second")
    await latest.buy_resale(GUILD, BUYER, offer.id)
    prices = await service.monitor(GUILD, STAFF)
    assert prices.pairs == 1 and prices.price_change == 20
