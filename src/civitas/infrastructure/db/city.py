"""Public projections exclude contract evidence, reasons, parties and balances."""

from contextlib import asynccontextmanager
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from civitas.app.city import Article, Draft, Section, Site
from civitas.domain.treasury import ContractStatus, Project

from .government import PostgresGovernmentRepository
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


class CityRepository(PostgresGovernmentRepository):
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
