"""Guild-scoped persistence for company jobs and shared d20 boards."""

import json
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import async_sessionmaker

from civitas.app.dice import Energy, TEMPLATES, Worker
from civitas.domain.ledger import LedgerError, LedgerErrorReason

from .careers import CareerRepository


class ExchangeRepository(CareerRepository):
    async def lock(self, discord_id, *, writing=True):
        guild = await self.ensure_guild(discord_id)
        await self._query("SELECT id FROM guilds WHERE id=:g FOR NO KEY UPDATE", g=guild)
        if writing and (await self._query(
            "SELECT read_only FROM economy_maintenance WHERE guild_id=:g FOR SHARE", g=guild,
        )).scalar():
            raise LedgerError(LedgerErrorReason.ECONOMY_READ_ONLY)
        return guild

    async def event_once(self, guild, user, action, subject, key, now):
        return (await self._query("""
            INSERT INTO exchange_events(guild_id,actor,action,subject,request_key,occurred_at)
            VALUES(:g,:user,:action,:subject,:key,:now) ON CONFLICT DO NOTHING RETURNING id
        """, g=guild, user=Decimal(user), action=action, subject=subject, key=key, now=now)).scalar()

    async def lock_accounts(self, accounts):
        await self._query("""
            SELECT id FROM financial_accounts WHERE id=ANY(:ids) ORDER BY id FOR NO KEY UPDATE
        """, ids=sorted(accounts))

    async def reserved(self, firm):
        return (await self._query("SELECT staff_reserved(:id)", id=firm)).scalar_one()

    async def firm(self, actor):
        return (await self._query("""
            SELECT id,name,created_at FROM organizations WHERE owner_citizen_id=:a ORDER BY id LIMIT 1
        """, a=actor)).first()

    async def positions(self, guild, actor):
        return (await self._query("""
            SELECT p.id,p.title,p.daily,p.slots,p.company_id,o.name,o.owner_citizen_id=:a AS mine,
                   p.closed_at IS NULL AS recruiting,count(t.id) AS filled,
                   max(t.id) FILTER(WHERE t.citizen_id=:a) AS current_id
            FROM staff_posts p JOIN organizations o ON o.id=p.company_id
            LEFT JOIN staff_terms t ON t.post_id=p.id AND t.ended_at IS NULL
            WHERE p.guild_id=:g GROUP BY p.id,o.id
            HAVING (p.closed_at IS NULL AND count(t.id)<p.slots)
                OR bool_or(t.citizen_id=:a) OR (o.owner_citizen_id=:a AND (p.closed_at IS NULL OR count(t.id)>0))
            ORDER BY current_id DESC NULLS LAST,mine DESC,p.id DESC
        """, g=guild, a=actor)).all()

    async def staff(self, post):
        return (await self._query("""
            SELECT t.id,c.discord_user_id FROM staff_terms t JOIN citizens c ON c.id=t.citizen_id
            WHERE t.post_id=:p AND t.ended_at IS NULL ORDER BY t.id
        """, p=post)).all()

    async def publish_post(self, guild, company, title, daily, slots, now, key):
        return (await self._query("""
            INSERT INTO staff_posts(guild_id,company_id,title,daily,slots,opened_at,request_key)
            VALUES(:g,:c,:title,:daily,:slots,:now,:key) RETURNING id
        """, g=guild, c=company, title=title, daily=daily, slots=slots, now=now, key=key)).scalar_one()

    async def stop_post(self, post, now):
        await self._query("UPDATE staff_posts SET closed_at=:now WHERE id=:p", p=post, now=now)

    async def employed(self, actor):
        return (await self._query("SELECT 1 FROM active_occupations WHERE citizen_id=:a", a=actor)).scalar()

    async def hire_staff(self, guild, citizen, post, now, key):
        return (await self._query("""
            INSERT INTO staff_terms(guild_id,citizen_id,post_id,started_at,request_key)
            VALUES(:g,:a,:p,:now,:key) RETURNING id
        """, g=guild, a=citizen, p=post, now=now, key=key)).scalar_one()

    async def contracts(self, guild, now):
        return (await self._query("""
            SELECT t.id,t.citizen_id,p.company_id,o.owner_citizen_id,p.daily,t.started_at,
                (SELECT count(*) FROM staff_payments a WHERE a.term_id=t.id) AS paid,
                (SELECT min(greatest(m.starts_at,t.started_at)) FROM civic_mandates m
                  WHERE m.citizen_id=t.citizen_id AND m.starts_at<=:now AND m.ends_at>t.started_at) AS mandate
            FROM staff_terms t JOIN staff_posts p ON p.id=t.post_id JOIN organizations o ON o.id=p.company_id
            WHERE t.guild_id=:g AND t.ended_at IS NULL ORDER BY t.id
        """, g=guild, now=now)).all()

    async def finish_staff(self, term, at, why):
        await self._query("UPDATE staff_terms SET ended_at=:at,end_reason=:why WHERE id=:t", t=term, at=at, why=why)

    async def paid_staff(self, guild, term, day, tx):
        await self._query("INSERT INTO staff_payments VALUES(:g,:term,:day,:tx)", g=guild, term=term, day=day, tx=tx)

    async def worker(self, citizen, now):
        firm = await self.firm(citizen.id)
        staff = 0
        if firm:
            staff = (await self._query("""
                SELECT count(*) FROM active_occupations j JOIN citizens c ON c.id=j.citizen_id
                JOIN guilds g ON g.id=c.guild_id LEFT JOIN admitted_users u
                  ON u.discord_guild_id=g.discord_guild_id AND u.discord_user_id=c.discord_user_id
                WHERE j.company_id=:firm AND c.status='VERIFIED' AND u.allowed IS NOT FALSE
                  AND NOT EXISTS (SELECT FROM civic_mandates m WHERE m.citizen_id=j.citizen_id
                                  AND m.starts_at<=:now AND m.ends_at>j.started_at)
            """, firm=firm.id, now=now)).scalar_one()
        job = (await self._query("""
            SELECT * FROM active_occupations j WHERE citizen_id=:id AND NOT EXISTS (
                SELECT FROM civic_mandates m WHERE m.citizen_id=j.citizen_id
                 AND m.starts_at<=:now AND m.ends_at>j.started_at)
        """, id=citizen.id, now=now)).first()
        wins = (await self._query("""
            SELECT count(*) FROM dice_rolls WHERE citizen_id=:id AND won
        """, id=citizen.id)).scalar_one()
        specialty = None
        if job:
            specialty = {"грузчик": "dock", "ит-специалист": "it", "dockworker": "dock",
                         "it specialist": "it"}.get(job.name_ru.casefold(), "other")
        boosts = (await self._query("""
            SELECT DISTINCT d.code FROM external_receipts x JOIN dice_rolls r ON x.roll_id=r.id
            JOIN dice_orders d ON d.id=r.order_id WHERE x.citizen_id=:a AND x.expires_at>:now
        """, a=citizen.id, now=now)).scalars()
        return Worker(citizen.id, citizen.discord_user_id, firm.id if firm else None,
                      firm.created_at if firm else None, staff, specialty, job.company_id if job else None,
                      job.started_at if job else None, wins,
                      tuple(TEMPLATES[c].audience for c in boosts))

    async def energy(self, citizen):
        row = (await self._query("SELECT remaining,next_at FROM dice_energy WHERE citizen_id=:a", a=citizen)).first()
        return Energy(*row) if row else Energy()

    async def save_energy(self, guild, actor, energy):
        await self._query("""
            INSERT INTO dice_energy VALUES(:g,:a,:n,:next)
            ON CONFLICT(citizen_id) DO UPDATE SET remaining=excluded.remaining,next_at=excluded.next_at
        """, g=guild, a=actor, n=energy.left, next=energy.next_at)

    async def restore_energy(self, guild, actor):
        await self._query("""
            DELETE FROM dice_energy WHERE guild_id=:g AND (CAST(:a AS bigint) IS NULL OR citizen_id=:a)
        """, g=guild, a=actor)

    async def publish(self, guild, code, tier, target, reward, size, rule, now, expiry, batch):
        return (await self._query("""
            INSERT INTO dice_orders(guild_id,code,tier,target,reward,size,rule,opened_at,expires_at,batch)
            VALUES(:g,:code,:tier,:target,:reward,:size,:rule,:now,:expiry,:batch)
            ON CONFLICT(guild_id,batch) DO NOTHING RETURNING id
        """, g=guild, code=code, tier=tier, target=target, reward=reward,
            size=size, rule=rule, now=now, expiry=expiry, batch=batch)).scalar()

    async def orders(self, guild, now):
        return (await self._query("""
            SELECT d.*,ARRAY(SELECT w.citizen_id FROM dice_waiting w WHERE w.order_id=d.id ORDER BY w.joined_at,w.citizen_id)
              AS waiting FROM dice_orders d WHERE d.guild_id=:g AND d.expires_at>:now ORDER BY d.id DESC
        """, g=guild, now=now)).all()

    async def member_ids(self, actors):
        return [(cid, int(uid)) for cid, uid in await self._query(
            "SELECT id,discord_user_id FROM citizens WHERE id=ANY(:ids) ORDER BY id", ids=list(actors),
        )]

    async def wait(self, guild, order, actor, now):
        await self._query("INSERT INTO dice_waiting VALUES(:g,:o,:a,:now) ON CONFLICT DO NOTHING",
                          g=guild, o=order, a=actor, now=now)

    async def leave(self, actor, order=None):
        await self._query("""
            DELETE FROM dice_waiting WHERE citizen_id=:a AND (CAST(:o AS bigint) IS NULL OR order_id=:o)
        """, a=actor, o=order)

    async def close_room(self, order):
        await self._query("DELETE FROM dice_waiting WHERE order_id=:id", id=order)
        await self._query("UPDATE dice_orders SET round_no=round_no+1 WHERE id=:id", id=order)

    async def cleanup(self, guild, now):
        await self._query("""
            DELETE FROM dice_waiting w USING dice_orders d WHERE w.order_id=d.id
              AND w.guild_id=:g AND d.expires_at<=:now
        """, g=guild, now=now)

    async def roll(self, guild, task, result, actor, company, now, tx, key):
        return (await self._query("""
            INSERT INTO dice_rolls(guild_id,order_id,round_no,citizen_id,company_id,rolled_at,face,bonuses,passed,
                                   won,personal,business,transaction_id,request_key,personal_progress,business_progress)
            VALUES(:g,:o,:r,:a,:c,:now,:face,CAST(:mods AS jsonb),:passed,:won,:p,:b,:tx,:key,:pp,:bp) RETURNING id
        """, g=guild, o=task.id, r=task.round_no, a=actor, c=company, now=now, face=result.face,
            mods=json.dumps(result.mods), passed=result.passed, won=result.won,
            p=result.personal, b=result.business, tx=tx, key=key,
            pp=result.personal_progress, bp=result.business_progress)).scalar_one()

    async def progress(self, actor, company):
        return (await self._query("""
            SELECT coalesce((SELECT personal_progress FROM dice_rolls
                              WHERE citizen_id=:a ORDER BY id DESC LIMIT 1),0),
                   coalesce((SELECT business_progress FROM dice_rolls
                              WHERE company_id=:c ORDER BY id DESC LIMIT 1),0)
        """, a=actor, c=company)).one()

    async def active_services(self, actor, now):
        rows = await self._query("""
            SELECT item,expires_at FROM external_receipts WHERE citizen_id=:a AND asset_id IS NULL
              AND (expires_at IS NULL OR expires_at>:now)
        """, a=actor, now=now)
        return dict(rows.tuples().all())

    async def external(self, guild, key):
        return (await self._query("""
            SELECT * FROM external_receipts WHERE guild_id=:g AND request_key=:key
        """, g=guild, key=key)).first()

    async def deliver(self, guild, actor, firm, code, item, now, key, *, tx=None, roll=None, hours=0):
        asset = None
        if item.kind:
            name = f"{item.ru} / {item.en}"
            purpose = "Трофей d20\nd20 trophy" if roll else "Внешний рынок\nImport"
            asset = (await self._query("""
                INSERT INTO assets(guild_id,kind,name,purpose,price,status,issued_by_citizen_id,
                                   issue_reason,issue_key,created_at)
                VALUES(:g,:kind,:name,:purpose,:price,'FOR_SALE',:a,:code,:key,:now) RETURNING id
            """, g=guild, kind=item.kind, name=name, purpose=purpose, price=item.price,
                a=actor, code=code, key="external:"+key, now=now)).scalar_one()
            await self._query("UPDATE assets SET owner_citizen_id=:a,status='SOLD' WHERE id=:id", a=actor, id=asset)
        await self._query("""
            INSERT INTO external_receipts(guild_id,citizen_id,company_id,request_key,item,created_at,
                                          expires_at,price,asset_id,roll_id,transaction_id)
            VALUES(:g,:a,:firm,:key,:code,:now,:expiry,:price,:asset,:roll,:tx)
        """, g=guild, a=actor, firm=firm, key=key, code=code, now=now, price=item.price, asset=asset,
            roll=roll, tx=tx, expiry=now+timedelta(hours=hours) if hours else None)

    async def earned(self, actor, roll):
        return (await self._query("""
            SELECT item FROM external_receipts WHERE citizen_id=:a AND roll_id=:r
        """, a=actor, r=roll)).scalar()

    async def publish_prize(self, guild, actor, roll, item):
        return (await self._query("""
            INSERT INTO newspaper(guild_id,author_id,category,headline,body,request_key)
            VALUES (:g,:a,'news',:headline,:body,:key) ON CONFLICT DO NOTHING RETURNING id
        """, g=guild, a=actor, key=f"prize:{roll}", headline=f"{item.ru} · {item.en}",
            body=f"Трофей за заказ №{roll} · Trophy from roll #{roll}")).scalar()

    async def monitor(self, guild, start, now):
        # All indicators use one MVCC snapshot. No individual balances leave the database.
        return (await self._query("""
            WITH entries AS (
                SELECT t.kind,t.created_at,a.kind account,a.citizen_id,e.delta
                FROM ledger_entries e JOIN financial_accounts a ON a.id=e.account_id
                JOIN financial_transactions t ON t.id=e.transaction_id
                WHERE e.guild_id=:g AND t.created_at<=:now
            ), cash AS (
                SELECT coalesce(-sum(delta),0) supply,
                    coalesce(-sum(delta) FILTER(WHERE created_at<:start),0) opening,
                    coalesce(-sum(delta) FILTER(WHERE created_at>=:start AND delta<0),0) issued,
                    coalesce(sum(delta) FILTER(WHERE created_at>=:start AND delta>0),0) removed,
                    coalesce(sum(delta) FILTER(WHERE created_at>=:start AND kind='IMPORT_PURCHASE'),0) imports
                FROM entries WHERE account='ISSUER'
            ), balances AS (
                SELECT c.id,coalesce(sum(e.delta),0) balance FROM citizens c
                LEFT JOIN entries e ON e.citizen_id=c.id AND e.account='PERSONAL'
                WHERE c.guild_id=:g GROUP BY c.id
            ), players AS (
                SELECT count(*) citizens,round(avg(balance),2) mean,
                    (percentile_disc(0.5) WITHIN GROUP(ORDER BY balance)
                     +percentile_disc(0.5) WITHIN GROUP(ORDER BY balance DESC))/2 median FROM balances
            ), rolls AS (
                SELECT d.tier,r.citizen_id,r.won,r.personal+r.business AS net,x.id trophy
                FROM dice_rolls r JOIN dice_orders d ON d.id=r.order_id
                LEFT JOIN external_receipts x ON x.roll_id=r.id
                WHERE r.guild_id=:g AND r.rolled_at BETWEEN :start AND :now
            ), prices AS (
                SELECT asset_id,avg(price) FILTER(WHERE closed_at<:start) previous,
                       avg(price) FILTER(WHERE closed_at>=:start) recent
                FROM asset_resales WHERE guild_id=:g AND status='COMPLETED'
                  AND closed_at BETWEEN :prior AND :now GROUP BY asset_id
            )
            SELECT cash.*,players.*,
                (SELECT count(DISTINCT citizen_id) FROM rolls) active,
                (SELECT count(trophy) FROM rolls) trophies,
                (SELECT count(*) FROM rolls) attempts,
                (SELECT coalesce(sum(net),0) FROM rolls) net,
                (SELECT json_object_agg(tier,ARRAY[attempts,wins,amount]) FROM (
                    SELECT tier,count(*) attempts,count(*) FILTER(WHERE won) wins,sum(net) amount
                    FROM rolls GROUP BY tier) categories) categories,
                (SELECT count(*) FROM prices WHERE previous IS NOT NULL AND recent IS NOT NULL) pairs,
                (SELECT round(100*(avg(recent/previous)-1),1) FROM prices) price_change,
                (SELECT coalesce(sum(delta),0) FROM entries WHERE account='PERSONAL'
                 AND kind IN ('SALARY','STAFF_SALARY') AND created_at>=:start) wages
            FROM cash CROSS JOIN players
        """, g=guild, start=start, prior=start-(now-start), now=now)).one()

    async def recent(self, actor, key=None):
        results = await self.history(actor, key=key)
        return results[0] if results else None

    async def history(self, actor, page=1, key=None):
        return (await self._query("""
            SELECT r.*,d.code,d.target,d.size,d.rule,x.item,x.asset_id,x.expires_at AS boost_until,
              (SELECT count(*) FROM dice_rolls x WHERE x.guild_id=r.guild_id AND x.request_key=r.request_key
                    AND x.passed) AS successes
            FROM dice_rolls r JOIN dice_orders d ON d.id=r.order_id
            LEFT JOIN external_receipts x ON x.roll_id=r.id
            WHERE r.citizen_id=:a AND (CAST(:key AS text) IS NULL OR r.request_key=:key)
            ORDER BY r.id DESC LIMIT 6 OFFSET :skip
        """, a=actor, key=key, skip=(page-1)*6)).all()


class ExchangeUnitOfWork:
    def __init__(self, engine):
        self.sessions = async_sessionmaker(engine)

    @asynccontextmanager
    async def __call__(self):
        async with self.sessions.begin() as session:
            yield ExchangeRepository(session)
