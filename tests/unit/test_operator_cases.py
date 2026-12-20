from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock

import pytest

from civitas.app.admin_operators import AdminOperatorPolicy
from civitas.app.court_cases import (
    AdministrativeOutcome, CaseKind, CourtCase, CourtCaseError, CourtCaseRepository, CourtCaseService, MeritsOutcome,
)

pytestmark = pytest.mark.asyncio
NOW = datetime(2026, 12, 1, tzinfo=UTC)
CASE = CourtCase(1, 5, CaseKind.CIVIL, 7, 107, 8, 108, False, False, None, None, "Private", NOW)


async def test_technical_access_is_opt_in_and_checked_before_repository_access():
    uow = Mock()
    cases = CourtCaseService(uow, guild_id=101)
    with pytest.raises(CourtCaseError, match="operator_required"):
        await cases.operator_cases(101, 777)
    with pytest.raises(CourtCaseError, match="operator_required"):
        await cases.operator_case(101, 777, CASE.id)
    with pytest.raises(CourtCaseError, match="operator_required"):
        await cases.close_case(101, 777, CASE.id, reason="Test", expected_hearing_at=None)
    uow.assert_not_called()


@pytest.mark.parametrize(("after_lock", "error"), [
    (replace(CASE, kind=CaseKind.ADMINISTRATIVE, administrative_outcome=AdministrativeOutcome.GRANTED), "already_decided"),
    (replace(CASE, kind=CaseKind.CRIMINAL, merits_outcome=MeritsOutcome.GUILTY), "already_decided"),
    (replace(CASE, closed_at=NOW, closure_reason="Duplicate"), "closed"),
    (replace(CASE, hearing_at=NOW), "hearing_changed"),
])
async def test_operator_must_recheck_case_after_lock(after_lock, error):
    repo = AsyncMock(spec=CourtCaseRepository)
    repo.get_case.side_effect = [CASE, after_lock]

    @asynccontextmanager
    async def uow():
        yield repo

    service = CourtCaseService(uow, guild_id=101, clock=lambda: NOW,
                               operator_policy=AdminOperatorPolicy(discord_guild_id=101, operator_user_ids={777}))
    with pytest.raises(CourtCaseError, match=error):
        await service.close_case(101, 777, CASE.id, reason="Duplicate", expected_hearing_at=None)
    repo.lock_election_cycle.assert_awaited_once_with(CASE.guild_id)
    repo.add_closure.assert_not_awaited()
