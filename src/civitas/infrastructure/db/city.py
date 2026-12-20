"""Public projections exclude contract evidence, reasons, parties and balances."""

from contextlib import asynccontextmanager
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from civitas.app.city import Article, Draft, Section, Site
from civitas.app.chronicle import Capsule, Milestone, Presidency
from civitas.app.districts import DistrictView, Facade
from civitas.app.seasons import Holiday
from civitas.domain.government import OfficeKind
from civitas.domain.treasury import ContractStatus, Project

from .districts import DistrictRepository, tower_rows
from .government import _effective_office_end
from .government_models import PublicOfficeRow as Office
from .models import CitizenRow
from .treasury_models import StateContractRow as Contract


async def city_sites(session, guild):
    rows = await session.execute(select(
        Contract.project, Contract.status, Contract.id, Contract.amount, Contract.closed_at,
        Contract.recipient_citizen_id,
    ).where(Contract.guild_id == guild, Contract.project.is_not(None),
            Contract.status != ContractStatus.CANCELLED).order_by(Contract.project))
    return tuple((Site(Project(p), ContractStatus(status), number, cost, date), owner)
                 for p, status, number, cost, date, owner in rows)


_READ = """
    SELECT n.id,c.discord_user_id,n.published_at,n.category,n.headline,n.body,n.project
    FROM newspaper n JOIN citizens c ON c.id=n.author_id AND n.guild_id=c.guild_id
    WHERE n.guild_id=:guild AND n.withdrawn_at IS NULL
"""


def _article(row):
    return Article(row.id, int(row.discord_user_id), row.published_at,
                   Draft(Section(row.category), row.headline, row.body, Project(row.project) if row.project else None))


class CityRepository(DistrictRepository):
    async def holidays(self, guild, at):
        rows = await self._session.execute(text("""
            SELECT DISTINCT ON (kind) kind,holiday_date,id FROM city_holidays
            WHERE discord_guild_id=:guild AND changed_at<=:at
            ORDER BY kind,changed_at DESC,id DESC
        """), dict(guild=Decimal(guild), at=at))
        return {k: Holiday(k, day, revision) for k, day, revision in rows}

    async def change_holiday(self, guild, user, kind, revision, day, at):
        return await self._session.scalar(text("""
            INSERT INTO city_holidays(discord_guild_id,actor_user_id,kind,previous_id,holiday_date,changed_at)
            VALUES (:guild,:actor,:kind,:revision,:day,:at)
            ON CONFLICT(discord_guild_id,kind,previous_id) DO NOTHING RETURNING id
        """), dict(guild=Decimal(guild), actor=Decimal(user), kind=kind, revision=revision, day=day, at=at))

    async def presidencies(self, guild, now, *, number=None, offset=0, limit=1):
        query = select(Office.id, CitizenRow.discord_user_id, Office.starts_at,
                       _effective_office_end(), Office.ends_at).join(
            CitizenRow, CitizenRow.id == Office.holder_citizen_id
        ).where(Office.guild_id == guild, CitizenRow.guild_id == guild,
                Office.office == OfficeKind.PRESIDENT.value, Office.starts_at <= now)
        if number is not None:
            query = query.where(Office.id == number)
        rows = (await self._session.execute(query.order_by(Office.starts_at.desc(), Office.id.desc())
                                            .offset(offset).limit(limit))).all()
        if not rows:
            return ()
        opened = (await self._session.execute(select(Contract.project, Contract.closed_at).where(
            Contract.guild_id == guild, Contract.status == ContractStatus.PAID, Contract.project.is_not(None),
            Contract.closed_at <= now).order_by(Contract.closed_at, Contract.id))).all()
        return tuple(Presidency(i, int(user), start, end, end < scheduled,
                                tuple(Project(key) for key, date in opened if start <= date < end))
                     for i, user, start, end, scheduled in rows)

    async def capsules(self, guild, now, *, number=None, offset=0, limit=1, reveal=True):
        # Only the detail query may return a letter. A scheduled successor does not count yet.
        rows = await self._session.execute(text("""
            SELECT c.id, a.discord_user_id, c.sealed_at, c.wait_terms, progress.elapsed,
                CASE WHEN progress.elapsed=c.wait_terms THEN progress.last_start END,
                CASE WHEN :reveal AND progress.elapsed=c.wait_terms THEN c.body END
            FROM time_capsules c JOIN citizens a ON a.id=c.author_id AND a.guild_id=c.guild_id
            CROSS JOIN LATERAL (
                SELECT count(*) AS elapsed, max(starts_at) AS last_start FROM (
                    SELECT starts_at FROM public_offices
                    WHERE guild_id=c.guild_id AND office='PRESIDENT'
                      AND starts_at > c.sealed_at AND starts_at <= :now
                    ORDER BY starts_at LIMIT c.wait_terms
                ) terms
            ) progress
            WHERE c.guild_id=:g AND c.withdrawn_at IS NULL AND (CAST(:id AS bigint) IS NULL OR c.id=:id)
            ORDER BY c.id DESC LIMIT :limit OFFSET :offset
        """), dict(g=guild, now=now, id=number, limit=limit, offset=offset, reveal=reveal and number is not None))
        return tuple(Capsule(i, int(user), at, wait, elapsed, opened, body)
                     for i, user, at, wait, elapsed, opened, body in rows)

    async def seal(self, actor, terms, body, key, now):
        params = dict(g=actor.guild_id, author=actor.id, key=key, terms=terms, body=body, now=now)
        await self._session.execute(text("""
            INSERT INTO time_capsules(guild_id,author_id,request_key,sealed_at,wait_terms,body)
            VALUES (:g,:author,:key,:now,:terms,:body) ON CONFLICT (guild_id,request_key) DO NOTHING
        """), params)
        return await self._session.scalar(text("""
            SELECT id FROM time_capsules WHERE guild_id=:g AND author_id=:author AND request_key=:key
                AND wait_terms=:terms AND body=:body AND withdrawn_at IS NULL
        """), params)

    async def withdraw_capsule(self, actor, number, now):
        return await self._session.scalar(text("""
            UPDATE time_capsules SET withdrawn_at=:now, withdrawn_by=:actor, body=NULL
            WHERE guild_id=:g AND id=:id AND withdrawn_at IS NULL RETURNING id
        """), dict(g=actor.guild_id, actor=actor.id, id=number, now=now))

    async def project_records(self, guild, before):
        return (await self._session.execute(select(
            Contract.project, Contract.created_at, Contract.reserved_at, Contract.submitted_at,
            Contract.closed_at, Contract.status,
        ).where(Contract.guild_id == guild, Contract.project.is_not(None),
                Contract.created_at < before).order_by(Contract.id))).all()

    async def district_snapshot(self, guild, before, rules):
        rows = await tower_rows(self._session, guild, before=before)
        count = await self._session.scalar(text("""
            SELECT count(*) FROM monuments WHERE guild_id=:g AND opened_at < :cut
                AND (closed_at IS NULL OR closed_at >= :cut)
        """), dict(g=guild, cut=before))
        return DistrictView(tuple((Facade(row.facade), rules.level(row.clients)) for row in rows), count,
                            tuple(tuple(r.decor) for r in rows) if any(r.decor for r in rows) else (),
                            tuple(r.name for r in rows if "ad" in r.decor))

    async def district_events(self, guild, start, before):
        rows = await self._session.execute(text("""
            SELECT moment,kind FROM (
                SELECT created_at AS moment,'tower' AS kind FROM organizations WHERE guild_id=:g
                UNION ALL SELECT opened_at,'monument' FROM monuments WHERE guild_id=:g
                UNION ALL SELECT closed_at,'retired' FROM monuments
                    WHERE guild_id=:g AND opened_at IS NOT NULL
            ) events WHERE moment < :cut AND moment >= coalesce(CAST(:start AS timestamptz), '-infinity')
            ORDER BY moment,kind
        """), dict(g=guild, start=start, cut=before))
        return tuple(Milestone(at, kind) for at, kind in rows)

    async def sites(self, guild):
        return await city_sites(self._session, guild)

    async def articles(self, guild, offset, limit):
        rows = await self._session.execute(text(_READ + " ORDER BY n.id DESC LIMIT :limit OFFSET :offset"),
                                           dict(guild=guild, offset=offset, limit=limit))
        return tuple(map(_article, rows))

    async def article(self, guild, number):
        row = (await self._session.execute(text(_READ + " AND n.id=:number"),
                                           dict(guild=guild, number=number))).one_or_none()
        return _article(row) if row else None

    async def publish(self, actor, draft, key):
        await self._session.execute(text("""
            INSERT INTO newspaper(guild_id,author_id,category,headline,body,project,request_key)
            VALUES (:guild,:author,:category,:headline,:body,:project,:key)
            ON CONFLICT(guild_id,request_key) DO NOTHING
        """), dict(guild=actor.guild_id, author=actor.id, category=draft.category.value, headline=draft.headline,
                   body=draft.body, project=draft.project.value if draft.project else None, key=key))
        row = (await self._session.execute(text(_READ+" AND n.request_key=:key"),
                                           dict(guild=actor.guild_id, key=key))).one_or_none()
        return _article(row) if row else None

    async def withdraw(self, guild, user, number):
        return await self._session.scalar(text("""
            UPDATE newspaper SET withdrawn_by=:actor,withdrawn_at=now()
            WHERE guild_id=:guild AND id=:number AND withdrawn_at IS NULL RETURNING id
        """), dict(guild=guild, actor=Decimal(user), number=number))


class CityUnitOfWork:
    def __init__(self, engine):
        self._sessions = async_sessionmaker(engine)

    @asynccontextmanager
    async def __call__(self):
        async with self._sessions.begin() as session:
            yield CityRepository(session)
