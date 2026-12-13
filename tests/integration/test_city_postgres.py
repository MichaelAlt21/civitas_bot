import asyncio
from datetime import timedelta

import pytest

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


async def test_project_lifecycle_and_one_site_per_building(pg_engine):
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
                deadline=clock.now+timedelta(days=1), reason="Plant trees", project=Project.PARK)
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
