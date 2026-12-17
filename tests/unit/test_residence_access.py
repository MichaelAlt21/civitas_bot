"""Service-level access boundaries for private visits."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from civitas.app.residences import Address, ResidenceError, ResidenceService
from civitas.domain.assets import AssetKind
from civitas.domain.citizens import CitizenStatus

pytestmark = pytest.mark.asyncio


@pytest.fixture
def setup():
    repo = AsyncMock()
    repo.get_citizens.return_value = (SimpleNamespace(id=3, guild_id=1, status=CitizenStatus.VERIFIED),)
    repo.get_asset.return_value = SimpleNamespace(kind=AssetKind.HOUSING, owner_citizen_id=7)
    repo.residence_state.return_value = (Address(18, "Home", 107, False), "blue", 23)
    repo.exhibits.return_value = ()

    @asynccontextmanager
    async def uow():
        yield repo

    return ResidenceService(uow, 100, AsyncMock()), repo


async def test_guest_cannot_change_style_invite_or_revoke_other_people(setup):
    service, repo = setup
    with pytest.raises(ResidenceError, match="denied"):
        await service.style(100, 103, 18, 23, "jade")
    with pytest.raises(ResidenceError, match="denied"):
        await service.invite(100, 103, 18, 23, 108)
    with pytest.raises(ResidenceError, match="denied"):
        await service.remove(100, 103, 18, 23, 108)
    with pytest.raises(ResidenceError, match="denied"):
        await service.visit(100, 103, 18, guests=True)
    repo.change_residence.assert_not_awaited()
    repo.guest_ids.assert_not_awaited()
    await service.remove(100, 103, 18, 23, 103)
    repo.remove_guest.assert_awaited_once()


async def test_outside_guild_and_company_housing_fail_closed(setup):
    service, repo = setup
    with pytest.raises(ResidenceError, match="denied"):
        await service.visit(200, 103, 18)
    repo.get_asset.assert_not_awaited()
    repo.get_asset.return_value.owner_citizen_id = None
    with pytest.raises(ResidenceError, match="denied"):
        await service.visit(100, 103, 18)
    repo.residence_state.assert_not_awaited()
    repo.exhibits.assert_not_awaited()


async def test_stale_revocation_cannot_cancel_a_new_invite(setup):
    service, repo = setup
    with pytest.raises(ResidenceError, match="stale"):
        await service.remove(100, 103, 18, 20, 103)
    repo.remove_guest.assert_not_awaited()
