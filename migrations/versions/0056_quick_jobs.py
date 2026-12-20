"""Company payroll, public service incompatibility and the d20 exchange."""
from alembic import op

revision = "0056_quick_jobs"
down_revision = "0055_case_closures"
branch_labels = depends_on = None


def _kinds(enabled):
    base = "'GENESIS','STARTER_GRANT','TRANSFER','NPC_PAYOUT','COMPANY_FEE','ORDER_FUND','ORDER_SETTLE','ORDER_REFUND'"
    excluded = ("'ASSET_PURCHASE','ASSET_RESALE','STATE_CONTRACT_PAYOUT','PRIVATE_JOB_FUND','PRIVATE_JOB_PAY',"
                "'PRIVATE_JOB_REFUND','COURT_FINE_HOLD','COURT_FINE_REFUND','COURT_FINE_SETTLE','CAREER_FEE','SALARY'")
    if enabled:
        excluded += ",'STAFF_SALARY','D20_REWARD','D20_PENALTY'"
    op.drop_constraint("ck_financial_transactions_kind", "financial_transactions", type_="check")
    op.create_check_constraint("ck_financial_transactions_kind", "financial_transactions", f"kind IN ({base},{excluded})")
    op.execute("DROP TRIGGER market_validate_posting ON financial_transactions")
    op.execute(f"""
        CREATE CONSTRAINT TRIGGER market_validate_posting AFTER INSERT ON financial_transactions
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.kind NOT IN ({excluded}))
        EXECUTE FUNCTION civitas_validate_market_posting()
    """)


def upgrade():
    _kinds(True)
    op.execute("""
        CREATE VIEW civic_mandates AS
          SELECT p.guild_id, holder_citizen_id citizen_id, office::text role, starts_at,
                 coalesce(i.confirmed_at, ends_at) ends_at
            FROM public_offices p LEFT JOIN impeachment_confirmations i ON i.term_id=p.id
          UNION ALL
          SELECT a.guild_id, n.candidate_citizen_id, 'JUDGE', a.starts_at,
                 least(a.ends_at,(SELECT min(second_signed_at) FROM court_removal_proposals r
                                  WHERE r.nomination_id=a.nomination_id))
            FROM court_appointments a JOIN court_nominations n ON n.id=a.nomination_id
          UNION ALL
          SELECT m.guild_id,m.subject_citizen_id,'PROSECUTOR',r.applied_at,
                 coalesce((SELECT min(x.applied_at) FROM prosecutor_resolutions x
                    WHERE x.guild_id=r.guild_id AND x.id>r.id),'infinity'::timestamptz)
            FROM prosecutor_resolutions r JOIN prosecutor_motions m ON m.id=r.motion_id WHERE m.action='APPOINT';

        CREATE TABLE staff_posts (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            guild_id bigint NOT NULL, company_id bigint NOT NULL,
            title varchar(48) NOT NULL CHECK(length(trim(title))>0),
            daily integer NOT NULL CHECK(daily BETWEEN 1 AND 1000000),
            slots integer NOT NULL CHECK(slots BETWEEN 1 AND 999),
            opened_at timestamptz NOT NULL, closed_at timestamptz, request_key text NOT NULL,
            UNIQUE(guild_id,id), UNIQUE(guild_id,request_key),
            FOREIGN KEY(guild_id,company_id) REFERENCES organizations(guild_id,id)
        );
        CREATE TABLE staff_terms (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            guild_id bigint NOT NULL, citizen_id bigint NOT NULL, post_id bigint NOT NULL,
            started_at timestamptz NOT NULL, ended_at timestamptz, end_reason text,
            request_key text NOT NULL, UNIQUE(guild_id,id), UNIQUE(guild_id,request_key),
            FOREIGN KEY(guild_id,post_id) REFERENCES staff_posts(guild_id,id),
            FOREIGN KEY(guild_id,citizen_id) REFERENCES citizens(guild_id,id),
            CHECK (ended_at IS NULL OR ended_at>=started_at)
        );
        CREATE UNIQUE INDEX staff_one_job ON staff_terms(citizen_id) WHERE ended_at IS NULL;
        CREATE VIEW active_occupations AS
          SELECT t.guild_id,t.citizen_id,t.started_at,c.name_ru,c.name_en,NULL::bigint company_id
            FROM career_terms t JOIN careers c ON c.id=t.career_id WHERE t.ended_at IS NULL
          UNION ALL
          SELECT t.guild_id,t.citizen_id,t.started_at,p.title,p.title,p.company_id
            FROM staff_terms t JOIN staff_posts p ON p.id=t.post_id WHERE t.ended_at IS NULL;
        CREATE TABLE staff_payments (
            guild_id bigint NOT NULL, term_id bigint NOT NULL, day_no integer NOT NULL CHECK(day_no>0),
            transaction_id bigint NOT NULL UNIQUE, PRIMARY KEY(term_id,day_no),
            FOREIGN KEY(guild_id,term_id) REFERENCES staff_terms(guild_id,id),
            FOREIGN KEY(guild_id,transaction_id) REFERENCES financial_transactions(guild_id,id)
        );
        CREATE FUNCTION check_employment() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          PERFORM id FROM citizens WHERE id=NEW.citizen_id FOR NO KEY UPDATE;
          IF EXISTS (SELECT FROM active_occupations WHERE citizen_id=NEW.citizen_id)
             OR EXISTS (SELECT FROM civic_mandates m WHERE m.citizen_id=NEW.citizen_id
                        AND m.starts_at<=NEW.started_at AND m.ends_at>NEW.started_at) THEN
            RAISE EXCEPTION 'Conflicting employment' USING ERRCODE='check_violation';
          END IF;
          IF TG_TABLE_NAME='staff_terms' THEN
            PERFORM id FROM staff_posts WHERE id=NEW.post_id FOR NO KEY UPDATE;
            IF NOT EXISTS (SELECT FROM staff_posts p JOIN organizations o ON o.id=p.company_id
              WHERE p.id=NEW.post_id AND p.closed_at IS NULL AND o.owner_citizen_id<>NEW.citizen_id
                AND p.slots>(SELECT count(*) FROM staff_terms WHERE post_id=p.id AND ended_at IS NULL)) THEN
              RAISE EXCEPTION 'Unavailable position' USING ERRCODE='check_violation';
            END IF;
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER one_job BEFORE INSERT ON staff_terms FOR EACH ROW EXECUTE FUNCTION check_employment();
        CREATE TRIGGER one_job BEFORE INSERT ON career_terms FOR EACH ROW EXECUTE FUNCTION check_employment();
        CREATE FUNCTION protect_staff_records() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_TABLE_NAME='staff_posts' THEN
            IF OLD.closed_at IS NULL AND NEW.closed_at>=OLD.opened_at
               AND (to_jsonb(OLD)-'closed_at')=(to_jsonb(NEW)-'closed_at') THEN RETURN NEW; END IF;
          ELSIF OLD.ended_at IS NULL AND NEW.ended_at IS NOT NULL AND NEW.end_reason IS NOT NULL
               AND (to_jsonb(OLD)-'ended_at'-'end_reason')=(to_jsonb(NEW)-'ended_at'-'end_reason') THEN
            RETURN NEW;
          END IF;
          RAISE EXCEPTION 'Immutable hiring terms' USING ERRCODE='check_violation';
        END $$;
        CREATE TRIGGER immutable_update BEFORE UPDATE ON staff_posts FOR EACH ROW EXECUTE FUNCTION protect_staff_records();
        CREATE TRIGGER immutable_update BEFORE UPDATE ON staff_terms FOR EACH ROW EXECUTE FUNCTION protect_staff_records();
        CREATE TRIGGER immutable_delete BEFORE DELETE OR TRUNCATE ON staff_posts
          FOR EACH STATEMENT EXECUTE FUNCTION civitas_reject_ledger_edit();
        CREATE TRIGGER immutable_delete BEFORE DELETE OR TRUNCATE ON staff_terms
          FOR EACH STATEMENT EXECUTE FUNCTION civitas_reject_ledger_edit();
        CREATE FUNCTION staff_reserved(company bigint) RETURNS bigint LANGUAGE sql STABLE AS $$
            SELECT coalesce(sum(p.daily),0) FROM staff_terms t JOIN staff_posts p ON p.id=t.post_id
             WHERE p.company_id=company AND t.ended_at IS NULL
        $$;
        CREATE FUNCTION protect_payroll() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE acct bigint; firm bigint;
        BEGIN
          IF TG_TABLE_NAME='staff_terms' THEN
            SELECT company_id INTO firm FROM staff_posts WHERE id=NEW.post_id;
            SELECT id INTO acct FROM financial_accounts WHERE organization_id=firm FOR NO KEY UPDATE;
          ELSE
            SELECT organization_id,id INTO firm,acct FROM financial_accounts
              WHERE id=NEW.account_id AND kind='COMPANY' FOR NO KEY UPDATE;
            IF firm IS NULL THEN RETURN NULL; END IF;
          END IF;
          IF coalesce((SELECT sum(delta) FROM ledger_entries WHERE account_id=acct),0)<staff_reserved(firm) THEN
            RAISE EXCEPTION 'Payroll reserve unavailable' USING ERRCODE='check_violation';
          END IF;
          RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER protect_payroll AFTER INSERT ON staff_terms
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION protect_payroll();
        CREATE CONSTRAINT TRIGGER protect_payroll AFTER INSERT ON ledger_entries
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.delta<0) EXECUTE FUNCTION protect_payroll();

        CREATE TABLE dice_energy (
            guild_id bigint NOT NULL, citizen_id bigint PRIMARY KEY,
            remaining smallint NOT NULL CHECK(remaining BETWEEN 0 AND 5), next_at timestamptz,
            CHECK((remaining=5)=(next_at IS NULL)),
            FOREIGN KEY(guild_id,citizen_id) REFERENCES citizens(guild_id,id)
        );
        CREATE TABLE dice_orders (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            guild_id bigint NOT NULL REFERENCES guilds(id), code text NOT NULL,
            tier smallint NOT NULL CHECK(tier BETWEEN 0 AND 3),
            target smallint NOT NULL CHECK(target BETWEEN 2 AND 20),
            reward integer NOT NULL CHECK(reward>0 AND reward%8=0),
            size smallint NOT NULL CHECK(size BETWEEN 1 AND 8),
            rule text NOT NULL CHECK(rule IN ('half','majority','all')),
            opened_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
            batch text NOT NULL, round_no bigint NOT NULL DEFAULT 1,
            UNIQUE(guild_id,batch), UNIQUE(guild_id,id)
        );
        CREATE TABLE dice_waiting (
            guild_id bigint NOT NULL, order_id bigint NOT NULL, citizen_id bigint NOT NULL,
            joined_at timestamptz NOT NULL, PRIMARY KEY(order_id,citizen_id),
            FOREIGN KEY(guild_id,order_id) REFERENCES dice_orders(guild_id,id),
            FOREIGN KEY(guild_id,citizen_id) REFERENCES citizens(guild_id,id)
        );
        CREATE TABLE dice_rolls (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            guild_id bigint NOT NULL, order_id bigint NOT NULL, round_no bigint NOT NULL,
            citizen_id bigint NOT NULL, company_id bigint, rolled_at timestamptz NOT NULL,
            face smallint NOT NULL CHECK(face BETWEEN 1 AND 20), bonuses jsonb NOT NULL,
            passed boolean NOT NULL, won boolean NOT NULL, personal integer NOT NULL, business integer NOT NULL,
            transaction_id bigint UNIQUE, request_key text NOT NULL,
            UNIQUE(guild_id,request_key,citizen_id),
            FOREIGN KEY(guild_id,order_id) REFERENCES dice_orders(guild_id,id),
            FOREIGN KEY(guild_id,citizen_id) REFERENCES citizens(guild_id,id),
            FOREIGN KEY(guild_id,company_id) REFERENCES organizations(guild_id,id),
            FOREIGN KEY(guild_id,transaction_id) REFERENCES financial_transactions(guild_id,id),
            CHECK((personal=0 AND business=0)=(transaction_id IS NULL)),
            CHECK((personal>=0 AND business>=0) OR (personal<=0 AND business<=0)),
            CHECK(business=0 OR company_id IS NOT NULL)
        );
        CREATE INDEX dice_history ON dice_rolls(citizen_id,id DESC);
        CREATE TABLE exchange_events (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, guild_id bigint NOT NULL REFERENCES guilds(id),
            actor numeric(20) NOT NULL, action text NOT NULL, subject bigint, request_key text NOT NULL,
            occurred_at timestamptz NOT NULL, UNIQUE(guild_id,request_key)
        );
    """)
    for table in ("staff_payments", "dice_rolls", "exchange_events"):
        op.execute(f"""CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON {table}
                     FOR EACH STATEMENT EXECUTE FUNCTION civitas_reject_ledger_edit()""")
    op.execute("""
        CREATE FUNCTION validate_exchange() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE tx financial_transactions%ROWTYPE; person bigint; firm bigint; wage bigint; income bigint; turnover bigint;
        BEGIN
          IF TG_TABLE_NAME='financial_transactions' THEN tx:=NEW;
          ELSE
            IF NEW.transaction_id IS NULL THEN RETURN NULL; END IF;
            SELECT * INTO STRICT tx FROM financial_transactions WHERE id=NEW.transaction_id;
            IF (TG_TABLE_NAME='staff_payments' AND tx.kind<>'STAFF_SALARY')
               OR (TG_TABLE_NAME='dice_rolls' AND tx.kind NOT IN ('D20_REWARD','D20_PENALTY')) THEN
                RAISE EXCEPTION 'Wrong payment kind' USING ERRCODE='check_violation';
            END IF;
          END IF;
          IF tx.kind='STAFF_SALARY' THEN
            SELECT t.citizen_id,p.company_id,p.daily INTO person,firm,wage FROM staff_payments a
              JOIN staff_terms t ON t.id=a.term_id JOIN staff_posts p ON p.id=t.post_id
              WHERE a.transaction_id=tx.id AND tx.idempotency_key='staff:'||t.id||':'||a.day_no
              AND t.started_at+a.day_no*interval '24 hours'<=least(tx.created_at,t.ended_at);
            income:=wage; turnover:=-wage;
          ELSE
            SELECT citizen_id,company_id,personal,business INTO person,firm,income,turnover FROM dice_rolls
              WHERE transaction_id=tx.id AND tx.actor_citizen_id=citizen_id
                AND tx.idempotency_key='d20:'||request_key||':'||citizen_id
                AND ((tx.kind='D20_REWARD' AND personal+business>0 AND won)
                  OR (tx.kind='D20_PENALTY' AND personal+business<0 AND face=1 AND NOT won));
          END IF;
          IF person IS NULL OR EXISTS (
              SELECT FROM ledger_entries e JOIN financial_accounts f ON f.id=e.account_id
              WHERE e.transaction_id=tx.id AND NOT coalesce(
                 (f.kind='PERSONAL' AND f.citizen_id=person AND e.delta=income)
                 OR (f.kind='COMPANY' AND f.organization_id=firm AND e.delta=turnover)
                 OR (f.kind='ISSUER' AND e.delta=-(income+turnover)),false)
          ) THEN RAISE EXCEPTION 'Invalid exchange posting' USING ERRCODE='check_violation'; END IF;
          RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER exchange_tx AFTER INSERT ON financial_transactions
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.kind IN ('STAFF_SALARY','D20_REWARD','D20_PENALTY'))
          EXECUTE FUNCTION validate_exchange();
        CREATE CONSTRAINT TRIGGER exchange_wage AFTER INSERT ON staff_payments
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION validate_exchange();
        CREATE CONSTRAINT TRIGGER exchange_roll AFTER INSERT ON dice_rolls
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION validate_exchange()
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN IF EXISTS(SELECT FROM exchange_events) OR EXISTS(SELECT FROM dice_rolls)
             OR EXISTS(SELECT FROM staff_posts) THEN RAISE EXCEPTION 'Cannot discard exchange history'; END IF; END $$;
        DROP TRIGGER exchange_tx ON financial_transactions;
        DROP TRIGGER protect_payroll ON ledger_entries;
        DROP TRIGGER one_job ON career_terms;
        DROP VIEW active_occupations,civic_mandates;
        DROP TABLE exchange_events,dice_rolls,dice_waiting,dice_orders,dice_energy,staff_payments,staff_terms,staff_posts;
        DROP FUNCTION validate_exchange(),protect_payroll(),staff_reserved(bigint),check_employment(),protect_staff_records()
    """)
    _kinds(False)
