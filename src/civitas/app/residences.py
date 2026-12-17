"""Personal residences. A guest receives only the public details of displayed pieces."""

from dataclasses import dataclass
from datetime import datetime

from .citizens import AccessDeniedReason, CitizenshipAccessError, is_discord_id
from civitas.domain.assets import AssetKind
from civitas.domain.citizens import CitizenStatus

THEMES = ("amber", "jade", "blue")
SLOTS = (1, 2, 3)
DISPLAY_KINDS = (AssetKind.TOOLS, AssetKind.EQUIPMENT)


class ResidenceError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Address:
    id: int
    name: str
    owner: int  # Discord ID
    mine: bool


@dataclass(frozen=True, slots=True)
class Piece:
    id: int
    name: str
    purpose: str
    kind: AssetKind
    issued: datetime
    transfers: int
    slot: int | None = None


@dataclass(frozen=True, slots=True)
class Interior:
    address: Address
    theme: str
    revision: int
    display: tuple[Piece, ...]
    guests: tuple[int, ...] = ()
    inventory: tuple[Piece, ...] = ()


class ResidenceService:
    def __init__(self, uow, guild_id, authorize, persisted=False):
        self._uow, self._guild, self._authorize = uow, guild_id, authorize
        self._persisted = persisted

    async def _actor(self, repo, guild, user):
        if guild != self._guild or not is_discord_id(user):
            raise ResidenceError("denied")
        if self._persisted:
            if not await repo.is_allowed(guild, user):
                raise CitizenshipAccessError(AccessDeniedReason.NOT_ALLOWED)
        else:
            await self._authorize(guild, user)
        people = await repo.get_citizens(guild, (user,))
        if not people or people[0].status != CitizenStatus.VERIFIED:
            raise ResidenceError("denied")
        return people[0]

    async def addresses(self, guild, user):
        async with self._uow() as repo:
            actor = await self._actor(repo, guild, user)
            return await repo.residence_addresses(actor)

    async def collection(self, guild, user):
        async with self._uow() as repo:
            actor = await self._actor(repo, guild, user)
            return await repo.exhibits(actor)

    async def _access(self, repo, actor, home_id):
        home = await repo.get_asset(actor.guild_id, home_id, lock=True)
        if not home or home.kind != AssetKind.HOUSING or home.owner_citizen_id is None:
            raise ResidenceError("denied")
        state = await repo.residence_state(actor, home_id)
        if not state:
            raise ResidenceError("denied")
        return state

    async def visit(self, guild, user, home_id, *, inventory=False, guests=False):
        async with self._uow() as repo:
            actor = await self._actor(repo, guild, user)
            address, theme, revision = await self._access(repo, actor, home_id)
            if not address.mine:
                if inventory or guests:
                    raise ResidenceError("denied")
                await repo.read_invitation(actor, home_id)
            return Interior(
                address, theme, revision, await repo.exhibits(actor, home_id),
                await repo.guest_ids(actor, home_id) if guests else (),
                await repo.exhibits(actor, home_id, available=True) if inventory else (),
            )

    async def _edit(self, repo, actor, home_id, revision, *, guest_exit=False):
        address, _, current = await self._access(repo, actor, home_id)
        if address.mine == guest_exit:
            raise ResidenceError("denied")
        if current != revision:
            raise ResidenceError("stale")

    async def style(self, guild, user, home_id, revision, theme):
        if theme not in THEMES:
            raise ResidenceError("stale")
        async with self._uow() as repo:
            actor = await self._actor(repo, guild, user)
            await self._edit(repo, actor, home_id, revision)
            await repo.change_residence(actor, home_id, revision, theme)

    async def furnish(self, guild, user, home_id, revision, slot, item_id):
        if slot not in SLOTS:
            raise ResidenceError("stale")
        async with self._uow() as repo:
            actor = await self._actor(repo, guild, user)
            await self._edit(repo, actor, home_id, revision)
            if item_id is not None:
                item = await repo.get_asset(actor.guild_id, item_id, lock=True)
                if not item or item.owner_citizen_id != actor.id or item.kind not in DISPLAY_KINDS:
                    raise ResidenceError("piece_missing")
            await repo.change_residence(actor, home_id, revision)
            await repo.set_display(actor, home_id, slot, item_id)

    async def invite(self, guild, user, home_id, revision, guest_user):
        if guest_user == user or not is_discord_id(guest_user):
            raise ResidenceError("guest_invalid")
        async with self._uow() as repo:
            actor = await self._actor(repo, guild, user)
            await self._edit(repo, actor, home_id, revision)
            try:
                guest = await self._actor(repo, guild, guest_user)
            except (CitizenshipAccessError, ResidenceError) as exc:
                raise ResidenceError("guest_invalid") from exc
            await repo.change_residence(actor, home_id, revision)
            await repo.add_guest(actor, home_id, guest.id)

    async def remove(self, guild, user, home_id, revision, guest_user):
        async with self._uow() as repo:
            actor = await self._actor(repo, guild, user)
            await self._edit(repo, actor, home_id, revision, guest_exit=user == guest_user)
            await repo.change_residence(actor, home_id, revision)
            await repo.remove_guest(actor, home_id, guest_user)
