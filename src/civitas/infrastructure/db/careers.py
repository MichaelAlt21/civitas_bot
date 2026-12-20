"""The catalog lock serializes slot changes, hires, departures and payroll per guild."""

import json
from contextlib import asynccontextmanager
from dataclasses import asdict
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from civitas.app.careers import CareerError, Catalog, Employment, Position, Terms

from .admission import PostgresAdmissionRepository
from .jobs import PostgresJobsRepository


class CareerRepository(PostgresJobsRepository):
    async def _query(self, query, **params):
        return await self._session.execute(text(query), params)

    async def admitted(self, guild_id, user_id):
        return await PostgresAdmissionRepository(self._session).is_allowed(guild_id, user_id, lock=True)

    async def official(self, guild, actor, now):
        return (await self._query("""
            SELECT EXISTS(SELECT FROM civic_mandates WHERE guild_id=:g AND citizen_id=:a
                         AND starts_at<=:now AND ends_at>:now)
        """, g=guild, a=actor, now=now)).scalar_one()

    async def staff_job(self, actor):
        return (await self._query("""
            SELECT EXISTS(SELECT FROM staff_terms WHERE citizen_id=:a AND ended_at IS NULL)
        """, a=actor)).scalar_one()

    async def release_officials(self, guild, now):
        await self._query("""
            UPDATE career_terms t SET ended_at=x.stop FROM (
              SELECT j.id, greatest(j.started_at,min(m.starts_at)) stop
                FROM career_terms j JOIN civic_mandates m ON m.citizen_id=j.citizen_id
               WHERE j.guild_id=:g AND j.ended_at IS NULL AND m.starts_at<=:now AND m.ends_at>j.started_at
               GROUP BY j.id
            ) x WHERE x.id=t.id AND t.ended_at IS NULL
        """, g=guild, now=now)

    async def start_catalog(self, guild):
        return (await self._query("""
            INSERT INTO career_catalogs(guild_id) VALUES (:g) ON CONFLICT DO NOTHING RETURNING guild_id
        """, g=guild)).scalar()

    async def save(self, guild, number, terms):
        if number is None:
            result = await self._query("""
                INSERT INTO careers(guild_id,name_ru,name_en,slots,daily,training,gear)
                VALUES (:g,:name_ru,:name_en,:slots,:daily,:training,:gear) RETURNING id
            """, g=guild, **asdict(terms))
        else:
            result = await self._query("""
                UPDATE careers SET name_ru=:name_ru,name_en=:name_en,slots=:slots,daily=:daily,
                  training=:training,gear=:gear WHERE guild_id=:g AND id=:id RETURNING id
            """, g=guild, id=number, **asdict(terms))
        await self._query("UPDATE career_catalogs SET revision=revision+1 WHERE guild_id=:g", g=guild)
        return result.scalar_one()

    async def catalog(self, guild, actor, cap):
        revision = (await self._query("""
            SELECT revision FROM career_catalogs WHERE guild_id=:g FOR UPDATE
        """, g=guild)).scalar_one()
        rows = await self._query("""
            SELECT c.*,count(t.id) AS occupied,coalesce(sum(t.daily),0) AS committed,
              array_agg(t.daily) FILTER (WHERE t.id IS NOT NULL) AS active_rates,
              EXISTS (SELECT FROM career_terms q WHERE q.career_id=c.id AND q.citizen_id=:actor) AS qualified
            FROM careers c LEFT JOIN career_terms t ON t.career_id=c.id AND t.ended_at IS NULL
            WHERE c.guild_id=:g GROUP BY c.id ORDER BY c.daily,c.id
        """, g=guild, actor=actor)
        positions = tuple(Position(r.id, Terms(r.name_ru, r.name_en, r.slots, r.daily, r.training, r.gear),
                                   r.occupied, r.committed, r.qualified, tuple(r.active_rates or ())) for r in rows)
        current = None
        if actor is not None:
            row = (await self._query("""
                SELECT t.id,t.career_id,t.daily,t.started_at,count(p.day_no) AS paid
                FROM career_terms t LEFT JOIN career_payments p ON p.term_id=t.id
                WHERE t.guild_id=:g AND t.citizen_id=:actor AND t.ended_at IS NULL GROUP BY t.id
            """, g=guild, actor=actor)).one_or_none()
            if row:
                current = Employment(*row)
        return Catalog(revision, positions, current, cap)

    async def replay(self, guild, citizen, career, key):
        row = (await self._query("""
            SELECT citizen_id,career_id FROM career_terms WHERE guild_id=:g AND request_key=:key
        """, g=guild, key=key)).one_or_none()
        if row and tuple(row) != (citizen, career):
            raise CareerError("stale")
        return row is not None

    async def hire(self, guild, actor, position, now, key, tx):
        await self._query("""
            INSERT INTO career_terms(guild_id,citizen_id,career_id,started_at,daily,fee,request_key,fee_tx)
            VALUES (:g,:actor,:job,:now,:daily,:fee,:key,:tx)
        """, g=guild, actor=actor, job=position.id, now=now, daily=position.terms.daily,
             fee=position.price, key=key, tx=tx)

    async def finish(self, term, now):
        await self._query("UPDATE career_terms SET ended_at=:now WHERE id=:term", term=term, now=now)

    async def event(self, guild, actor, action, details):
        await self._query("""
            INSERT INTO career_events(guild_id,actor,action,details) VALUES (:g,:actor,:action,CAST(:details AS jsonb))
        """, g=guild, actor=Decimal(actor), action=action, details=json.dumps(details))

    async def next_due(self, guild, actor, now):
        # The caller holds the citizen lock shared with hires and resignations.
        row = (await self._query("""
            SELECT t.id,t.career_id,t.daily,t.started_at,count(p.day_no) AS paid
            FROM career_terms t LEFT JOIN career_payments p ON p.term_id=t.id
            WHERE t.guild_id=:g AND t.citizen_id=:actor GROUP BY t.id
            HAVING t.started_at + (count(p.day_no)+1)*interval '24 hours' <= least(t.ended_at,:now)
            ORDER BY t.started_at,t.id LIMIT 1
        """, g=guild, actor=actor, now=now)).one_or_none()
        return Employment(*row) if row else None

    async def due(self, guild_id, now):
        rows = await self._query("""
            SELECT c.discord_user_id FROM career_terms t JOIN citizens c ON t.citizen_id=c.id
            JOIN guilds g ON g.id=t.guild_id LEFT JOIN career_payments p ON p.term_id=t.id
            WHERE g.discord_guild_id=:g AND c.status='VERIFIED'
            GROUP BY t.id,c.discord_user_id
            HAVING t.started_at + (count(p.day_no)+1)*interval '24 hours' <= least(t.ended_at,:now)
            ORDER BY t.started_at + count(p.day_no)*interval '24 hours',t.id
        """, g=Decimal(guild_id), now=now)
        return tuple(dict.fromkeys(map(int, rows.scalars())))

    async def spend(self, period, cap, daily):
        if daily > cap:
            return False
        saved = (await self._query("""
            INSERT INTO budget_articles (period_id,code,cap,personal_cap,spent)
            VALUES (:period,'payroll',:cap,0,:daily)
            ON CONFLICT (period_id,code) DO UPDATE SET spent=budget_articles.spent+:daily
            WHERE budget_articles.spent+:daily <= least(budget_articles.cap,:cap) RETURNING spent
        """, period=period, cap=cap, daily=daily)).scalar()
        if saved is None:
            return False
        await self._query("UPDATE budget_periods SET spent_total=spent_total+:daily WHERE id=:period",
                          period=period, daily=daily)
        return True

    async def record_pay(self, guild, term, day, period, tx):
        await self._query("""
            INSERT INTO career_payments(guild_id,term_id,day_no,period_id,transaction_id)
            VALUES (:g,:term,:day,:period,:tx)
        """, g=guild, term=term, day=day, period=period, tx=tx)


class CareerUnitOfWork:
    def __init__(self, engine):
        self._sessions = async_sessionmaker(engine)

    @asynccontextmanager
    async def __call__(self):
        async with self._sessions.begin() as session:
            yield CareerRepository(session)
