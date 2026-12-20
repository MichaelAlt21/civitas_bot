"""Read a citizen's public offices, companies and owned property without balances."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from civitas.app.authorization import Authorizer, as_async_authorizer
from civitas.domain.assets import Asset
from civitas.domain.citizens import Citizen, CitizenStatus
from civitas.domain.government import OfficeKind, OfficeTerm
from civitas.domain.market import Company


@dataclass(frozen=True, slots=True)
class Occupation:
    judge: bool = False
    prosecutor: bool = False
    job_ru: str | None = None
    job_en: str | None = None


class ProfileRepository(Protocol):
    async def occupation(self, guild: int, actor: int, at: datetime) -> Occupation: ...

    async def get_profile(self, guild_id: int, user_id: int) -> Citizen | None: ...

    async def list_offices(self, guild_id: int, at: datetime) -> tuple[OfficeTerm, ...]: ...

    async def list_owned_companies(self, guild_id: int, citizen_id: int) -> tuple[Company, ...]: ...

    async def list_owned_assets(
        self, guild_id: int, citizen_id: int, company_id: int | None, limit: int, *, offset: int = 0,
    ) -> tuple[Asset, ...]: ...


@dataclass(frozen=True, slots=True)
class ProfileDetails:
    citizen: Citizen
    offices: tuple[OfficeKind, ...] = ()
    companies: tuple[str, ...] = ()
    assets: tuple[str, ...] = ()
    terms: tuple[OfficeTerm, ...] = ()
    occupation: Occupation = Occupation()

    def main_role(self) -> str | None:
        if OfficeKind.PRESIDENT in self.offices:
            return "profile.office.president"
        if self.occupation.judge:
            return "desk.judge"
        if OfficeKind.PARLIAMENT in self.offices:
            return "profile.office.parliament"
        if self.occupation.prosecutor:
            return "desk.prosecutor"
        if self.companies:
            return "profile.owner"
        return None


class ProfileService:
    def __init__(
        self, unit_of_work: Callable[[], AbstractAsyncContextManager[ProfileRepository]],
        *, authorize: Authorizer, clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock
        self._authorize = as_async_authorizer(authorize)

    async def get_profile(self, guild_id: int | None, user_id: int) -> ProfileDetails | None:
        await self._authorize(guild_id, user_id)
        assert guild_id is not None  # Authorization requires the configured guild.
        async with self._unit_of_work() as repository:
            citizen = await repository.get_profile(guild_id, user_id)
            if citizen is None:
                return None
            at = self._clock()
            active = citizen.status == CitizenStatus.VERIFIED
            terms = await repository.list_offices(citizen.guild_id, at) if active else ()
            occupation = await repository.occupation(citizen.guild_id, citizen.id, at) if active else Occupation()
            companies = await repository.list_owned_companies(citizen.guild_id, citizen.id)
            assets = await repository.list_owned_assets(citizen.guild_id, citizen.id, None, 5)
        return ProfileDetails(
            citizen,
            tuple(term.office for term in terms if term.holder_citizen_id == citizen.id),
            tuple(company.name for company in companies[:5]),
            tuple(asset.name for asset in assets),
            tuple(term for term in terms if term.holder_citizen_id == citizen.id),
            occupation,
        )
