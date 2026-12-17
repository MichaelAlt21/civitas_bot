"""Residence projections and changes within the asset unit of work."""

from decimal import Decimal

from sqlalchemy import text

from civitas.app.residences import Address, Piece, ResidenceError
from civitas.domain.assets import AssetKind


_ACCESS = """
    FROM residences r
    JOIN assets h ON h.guild_id=r.guild_id AND h.id=r.home_id
    JOIN citizens c ON c.guild_id=r.guild_id AND c.id=h.owner_citizen_id
    LEFT JOIN residence_guests g ON g.home_id=r.home_id AND g.guest_id=:actor
    WHERE r.guild_id=:guild AND (c.id=:actor OR g.guest_id IS NOT NULL)
"""


def _address(row, actor):
    return Address(row.home_id, row.name, int(row.discord_user_id), row.owner_citizen_id == actor.id)


class ResidenceRepository:
    async def _room_query(self, actor, sql, **fields):
        return await self._session.execute(text(sql), dict(guild=actor.guild_id, actor=actor.id, **fields))

    async def residence_addresses(self, actor):
        rows = await self._room_query(actor, """
            SELECT r.home_id, h.name, c.discord_user_id, h.owner_citizen_id
        """ + _ACCESS + " ORDER BY (c.id=:actor) DESC, r.home_id")
        return tuple(_address(row, actor) for row in rows)

    async def residence_state(self, actor, home_id):
        row = (await self._room_query(actor, """
            SELECT r.home_id, h.name, c.discord_user_id, h.owner_citizen_id, r.theme, r.revision
        """ + _ACCESS + " AND r.home_id=:home", home=home_id)).one_or_none()
        return (_address(row, actor), row.theme, row.revision) if row else None

    async def exhibits(self, actor, home_id=None, *, available=False):
        scope = "a.owner_citizen_id=:actor"
        if home_id is not None:
            scope = (scope + " AND (d.home_id IS NULL OR d.home_id=:home)" if available else
                     "d.home_id=:home AND a.owner_citizen_id=(SELECT owner_citizen_id FROM assets WHERE id=:home)")
        rows = await self._room_query(actor, """
            SELECT a.id, a.name, a.purpose, a.kind, a.created_at, d.slot,
                (SELECT count(*) FROM asset_resales x WHERE x.guild_id=a.guild_id
                 AND x.asset_id=a.id AND x.status='COMPLETED') AS transfers
            FROM assets a
            LEFT JOIN residence_displays d ON d.item_id=a.id
            WHERE a.guild_id=:guild AND a.kind IN ('equipment','tools') AND
        """ + scope + " ORDER BY d.slot, a.id", home=home_id)
        return tuple(Piece(r.id, r.name, r.purpose, AssetKind(r.kind), r.created_at, r.transfers, r.slot)
                     for r in rows)

    async def change_residence(self, actor, home_id, revision, theme=None):
        updated = await self._room_query(actor, """
            UPDATE residences SET theme=coalesce(:theme,theme), revision=nextval('residence_version')
            WHERE guild_id=:guild AND home_id=:home AND revision=:revision RETURNING home_id
        """, home=home_id, revision=revision, theme=theme)
        if updated.scalar_one_or_none() is None:
            raise ResidenceError("stale")

    async def set_display(self, actor, home_id, slot, item_id):
        await self._room_query(actor, """
            DELETE FROM residence_displays WHERE guild_id=:guild AND home_id=:home
            AND (slot=:slot OR item_id=:item)
        """, home=home_id, slot=slot, item=item_id)
        if item_id is not None:
            added = await self._room_query(actor, """
                INSERT INTO residence_displays(guild_id,home_id,slot,item_id)
                VALUES (:guild,:home,:slot,:item) ON CONFLICT DO NOTHING RETURNING item_id
            """, home=home_id, slot=slot, item=item_id)
            if added.scalar_one_or_none() is None:
                raise ResidenceError("elsewhere")

    async def guest_ids(self, actor, home_id):
        rows = await self._room_query(actor, """
            SELECT c.discord_user_id FROM residence_guests g
            JOIN citizens c ON c.guild_id=g.guild_id AND c.id=g.guest_id
            WHERE g.guild_id=:guild AND g.home_id=:home ORDER BY c.id
        """, home=home_id)
        return tuple(int(n) for n in rows.scalars())

    async def add_guest(self, actor, home_id, guest_id):
        added = await self._room_query(actor, """
            INSERT INTO residence_guests(guild_id,home_id,guest_id)
            VALUES (:guild,:home,:guest) ON CONFLICT DO NOTHING RETURNING guest_id
        """, home=home_id, guest=guest_id)
        if added.scalar_one_or_none() is None:
            raise ResidenceError("already")

    async def read_invitation(self, actor, home_id):
        await self._room_query(actor, """
            UPDATE residence_guests SET seen=true
            WHERE guild_id=:guild AND home_id=:home AND guest_id=:actor AND NOT seen
        """, home=home_id)

    async def remove_guest(self, actor, home_id, guest_user):
        removed = await self._room_query(actor, """
            DELETE FROM residence_guests g USING citizens c
            WHERE g.guild_id=:guild AND g.home_id=:home AND c.guild_id=g.guild_id
            AND g.guest_id=c.id AND c.discord_user_id=:uid RETURNING g.guest_id
        """, home=home_id, uid=Decimal(guest_user))
        if removed.scalar_one_or_none() is None:
            raise ResidenceError("stale")
