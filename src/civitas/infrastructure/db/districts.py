"""District projections and append-only facade choices, scoped to one guild."""

from sqlalchemy import text

from civitas.app.districts import DistrictError, DistrictView, Facade, Monument

from .government import PostgresGovernmentRepository


async def tower_rows(session, guild, *, before=None):
    return (await session.execute(text("""
        SELECT o.id, o.name, o.activity, o.owner_citizen_id,
               ARRAY(SELECT DISTINCT CASE WHEN e.roll_id IS NOT NULL THEN 'badge' ELSE e.item END
                     FROM external_receipts e JOIN organizations org ON e.company_id=org.id
                     WHERE e.company_id=o.id AND e.citizen_id=org.owner_citizen_id
                       AND e.created_at < coalesce(CAST(:before AS timestamptz), now())
                       AND (e.roll_id IS NOT NULL OR e.expires_at IS NULL
                            OR e.expires_at>coalesce(CAST(:before AS timestamptz), now()))
                     ORDER BY 1) AS decor,
               coalesce(last.id,0) AS revision,
               coalesce(last.facade, CASE mod(o.id-1,3) WHEN 0 THEN 'jade'
                   WHEN 1 THEN 'amber' ELSE 'sapphire' END) AS facade,
               (SELECT count(DISTINCT buyer_citizen_id) FROM orders
                WHERE guild_id=o.guild_id AND seller_company_id=o.id AND status='COMPLETED'
                AND closed_at < coalesce(CAST(:before AS timestamptz), 'infinity')) AS clients
        FROM organizations o LEFT JOIN LATERAL (
            SELECT id,facade FROM tower_designs WHERE company_id=o.id AND guild_id=o.guild_id
            AND changed_at < coalesce(CAST(:before AS timestamptz), 'infinity')
            ORDER BY id DESC LIMIT 1
        ) AS last ON true
        WHERE o.guild_id=:g AND o.created_at < coalesce(CAST(:before AS timestamptz), 'infinity')
        ORDER BY o.id
    """), dict(g=guild, before=before))).all()


async def district_overview(session, actor, senator, rules):
    towers = await tower_rows(session, actor.guild_id)
    rows = await session.execute(text("""
        SELECT id, opened_at IS NOT NULL AS public, consent_at IS NULL AS needs_consent
        FROM monuments WHERE guild_id=:g AND closed_at IS NULL AND (
            opened_at IS NOT NULL OR (consent_at IS NULL AND subject_id=:actor)
            OR (consent_at IS NOT NULL AND :senator AND :actor NOT IN (proposer_id,subject_id))
        ) ORDER BY id
    """), dict(g=actor.guild_id, actor=actor.id, senator=senator))
    public, pending = 0, []
    for number, opened, consent in rows:
        if opened:
            public += 1
        else:
            pending.append(("monument_consent" if consent else "monument_review", number))
    skyline = tuple((Facade(row.facade), rules.level(row.clients)) for row in towers)
    hosts = await session.scalars(text("""
        SELECT c.discord_user_id FROM external_receipts e JOIN citizens c ON e.citizen_id=c.id
        WHERE e.guild_id=:g AND e.item='party' AND e.created_at<=now() AND e.expires_at>now()
        ORDER BY e.id
    """), dict(g=actor.guild_id))
    return DistrictView(skyline, public, tuple(tuple(r.decor) for r in towers) if any(r.decor for r in towers) else (),
                        tuple(r.name for r in towers if "ad" in r.decor), tuple(map(int, hosts))), pending


_MONUMENT = """
    SELECT m.id, p.discord_user_id AS proposer, s.discord_user_id AS subject,
           m.title, m.inscription, m.consent_at, m.opened_at
    FROM monuments m
    JOIN citizens p ON p.id=m.proposer_id AND p.guild_id=m.guild_id
    JOIN citizens s ON s.id=m.subject_id AND s.guild_id=m.guild_id
    WHERE m.guild_id=:g AND m.closed_at IS NULL
"""


def _item(row):
    return Monument(row.id, int(row.proposer), int(row.subject), row.title,
                    row.inscription, row.consent_at, row.opened_at)


class DistrictRepository(PostgresGovernmentRepository):
    async def tower_rows(self, guild):
        return await tower_rows(self._session, guild)

    async def lock_firm(self, guild, company):
        return (await self._session.execute(text("""
            SELECT owner_citizen_id FROM organizations WHERE guild_id=:g AND id=:id FOR UPDATE
        """), dict(g=guild, id=company))).one_or_none()

    async def latest_design(self, company):
        return await self._session.scalar(text("""
            SELECT coalesce(max(id),0) FROM tower_designs WHERE company_id=:company
        """), dict(company=company))

    async def design_by_key(self, guild, key):
        return (await self._session.execute(text("""
            SELECT actor_id,company_id,facade FROM tower_designs WHERE guild_id=:g AND request_key=:key
        """), dict(g=guild, key=key))).one_or_none()

    async def set_design(self, actor, company, facade, key, now):
        saved = await self._session.scalar(text("""
            INSERT INTO tower_designs(guild_id,company_id,actor_id,facade,request_key,changed_at)
            VALUES (:g,:company,:actor,:facade,:key,:now) ON CONFLICT DO NOTHING RETURNING id
        """), dict(g=actor.guild_id, company=company, actor=actor.id, facade=facade.value, key=key, now=now))
        if not saved:
            raise DistrictError("stale")

    async def monuments(self, guild, *, pending):
        rows = await self._session.execute(text(_MONUMENT + """
            AND (m.opened_at IS NULL)=:pending ORDER BY m.opened_at DESC,m.id DESC
        """), dict(g=guild, pending=pending))
        return tuple(map(_item, rows))

    async def monument(self, guild, number, *, lock=False):
        stmt = _MONUMENT + " AND m.id=:id" + (" FOR UPDATE OF m" if lock else "")
        row = (await self._session.execute(text(stmt), dict(g=guild, id=number))).one_or_none()
        return _item(row) if row else None

    async def nominate(self, actor, subject, title, inscription, key, now):
        number = await self._session.scalar(text("""
            INSERT INTO monuments(guild_id,proposer_id,subject_id,title,inscription,request_key,proposed_at)
            VALUES (:g,:actor,:subject,:title,:inscription,:key,:now)
            ON CONFLICT DO NOTHING RETURNING id
        """), dict(g=actor.guild_id, actor=actor.id, subject=subject.id, title=title,
                   inscription=inscription, key=key, now=now))
        if not number:
            number = await self._session.scalar(text("""
                SELECT id FROM monuments WHERE guild_id=:g AND request_key=:key AND proposer_id=:actor
                AND subject_id=:subject AND title=:title AND inscription=:inscription AND closed_at IS NULL
            """), dict(g=actor.guild_id, key=key, actor=actor.id, subject=subject.id,
                       title=title, inscription=inscription))
        if not number:
            raise DistrictError("taken")
        return number

    async def decide(self, actor, number, action, now):
        if action == "consent":
            change = "consent_at=:now"
        elif action == "approve":
            change = "senator_id=:actor,opened_at=:now"
        elif action in {"decline", "cancel", "reject", "retire"}:
            change = "closed_by=:actor,closed_at=:now"
        else:
            raise DistrictError("invalid")
        await self._session.execute(text(
            "UPDATE monuments SET " + change + " WHERE id=:id AND guild_id=:g AND closed_at IS NULL"
        ), dict(g=actor.guild_id, id=number, actor=actor.id, now=now))
