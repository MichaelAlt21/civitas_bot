from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from civitas.app.agenda import Agenda, AgendaRepository, AgendaService, Notice
from civitas.app.citizens import CitizenshipAccessError
from civitas.app.districts import DistrictView
from civitas.domain.citizens import Citizen, CitizenStatus
from civitas.domain.government import ElectionStatus, OfficeKind

pytestmark = pytest.mark.asyncio
NOW = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture
def desk():
    repo = AsyncMock(spec=AgendaRepository)
    repo.is_allowed.return_value = True
    repo.public_sites.return_value = ()
    repo.districts.return_value = (DistrictView(), [])
    repo.get_profile.return_value = Citizen(5, 1, 105, CitizenStatus.VERIFIED, NOW, NOW)
    repo.get_active_court_nomination.return_value = repo.get_active_prosecutor.return_value = None
    repo.list_offices.return_value = repo.court_notices.return_value = repo.assignments.return_value = ()

    @asynccontextmanager
    async def uow():
        yield repo

    return repo, AgendaService(uow, guild_id=101, commissioners=frozenset({105}), reviewers=frozenset(),
                               arbiters=frozenset(), operators=frozenset(), government_enabled=True, clock=lambda: NOW)


async def test_denied_or_unverified_has_no_agenda(desk):
    repo, service = desk
    with pytest.raises(CitizenshipAccessError):
        await service.load(102, 105)
    repo.is_allowed.assert_not_awaited()
    repo.is_allowed.return_value = False
    assert await service.load(101, 105) == Agenda(access_revoked=True)
    repo.get_profile.assert_not_awaited()
    repo.is_allowed.return_value = True
    repo.get_profile.return_value = Citizen(5, 1, 105, CitizenStatus.LEFT, NOW, NOW)
    assert await service.load(101, 105) == Agenda()
    repo.assignments.assert_not_awaited()
    repo.diagnostics.assert_not_awaited()


async def test_voting_reminder_uses_snapshot_extension_and_candidate_conflict(desk):
    repo, service = desk
    end = NOW + timedelta(hours=12)
    poll = SimpleNamespace(id=4, office=OfficeKind.PRESIDENT, candidate_citizen_ids=(5,),
                           ballot_url="https://poll.example.test/4",
                           eligible_citizen_ids=(5, 7), status=ElectionStatus.EXTENDED,
                           closes_at=NOW - timedelta(hours=12), extended_until=end)
    repo.list_unfinished_elections.return_value = [poll]
    data = await service.load(101, 105)
    assert data.voting == ((OfficeKind.PRESIDENT, end),) and not data.items
    assert data.poll_links == ((OfficeKind.PRESIDENT, poll.ballot_url),)
    poll.candidate_citizen_ids = (7,)
    poll.eligible_citizen_ids = (7,)
    data = await service.load(101, 105)
    assert not data.voting and not data.poll_links and data.items == (Notice("election", 4, end),)
    poll.eligible_citizen_ids = (5, 7)
    poll.extended_until = NOW
    assert not (await service.load(101, 105)).voting
    poll.status = ElectionStatus.PENDING_CERTIFICATION
    protocol = SimpleNamespace(recorded_by_citizen_id=5)
    repo.get_election.return_value = SimpleNamespace(protocol=protocol, cancellation=None, certified_at=None,
                                                      is_cancelled=False)
    assert not (await service.load(101, 105)).items
    protocol.recorded_by_citizen_id = 7
    assert (await service.load(101, 105)).items == (Notice("protocol", 4),)
