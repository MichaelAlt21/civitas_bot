"""Standing vacancies, qualification purchases and daily payroll."""

from alembic import op

revision = "0046_careers"
down_revision = "0045_case_substitute_guard"
branch_labels = depends_on = None


def _kinds(enable):
    base = "'GENESIS','STARTER_GRANT','TRANSFER','NPC_PAYOUT','COMPANY_FEE','ORDER_FUND','ORDER_SETTLE','ORDER_REFUND'"
    excluded = ("'ASSET_PURCHASE','ASSET_RESALE','STATE_CONTRACT_PAYOUT','PRIVATE_JOB_FUND','PRIVATE_JOB_PAY',"
                "'PRIVATE_JOB_REFUND','COURT_FINE_HOLD','COURT_FINE_REFUND','COURT_FINE_SETTLE'")
    if enable:
        excluded += ",'CAREER_FEE','SALARY'"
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
        CREATE TABLE career_catalogs (
          guild_id bigint PRIMARY KEY REFERENCES guilds(id), revision bigint NOT NULL DEFAULT 1
        );
        CREATE TABLE careers (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          guild_id bigint NOT NULL REFERENCES career_catalogs(guild_id),
          name_ru varchar(48) NOT NULL, name_en varchar(48) NOT NULL,
          slots integer NOT NULL CHECK(slots BETWEEN 0 AND 999),
          daily integer NOT NULL CHECK(daily BETWEEN 1 AND 1000000),
          training integer NOT NULL CHECK(training BETWEEN 0 AND 1000000),
          gear integer NOT NULL CHECK(gear BETWEEN 0 AND 1000000),
          UNIQUE(guild_id,id), UNIQUE(guild_id,name_ru), UNIQUE(guild_id,name_en)
        );
        CREATE TABLE career_terms (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          guild_id bigint NOT NULL, citizen_id bigint NOT NULL, career_id bigint NOT NULL,
          started_at timestamptz NOT NULL, ended_at timestamptz,
          daily integer NOT NULL CHECK(daily > 0), fee integer NOT NULL CHECK(fee >= 0),
          request_key varchar(80) NOT NULL, fee_tx bigint UNIQUE,
          FOREIGN KEY(guild_id,career_id) REFERENCES careers(guild_id,id),
          FOREIGN KEY(guild_id,citizen_id) REFERENCES citizens(guild_id,id),
          FOREIGN KEY(guild_id,fee_tx) REFERENCES financial_transactions(guild_id,id),
          UNIQUE(guild_id,request_key), UNIQUE(guild_id,id),
          CHECK(ended_at IS NULL OR ended_at >= started_at),
          CHECK((fee=0) = (fee_tx IS NULL))
        );
        CREATE UNIQUE INDEX career_active ON career_terms(guild_id,citizen_id) WHERE ended_at IS NULL;
        CREATE UNIQUE INDEX career_once ON career_terms(guild_id,citizen_id,career_id) WHERE fee>0;
        CREATE TABLE career_payments (
          guild_id bigint NOT NULL, term_id bigint NOT NULL, day_no integer NOT NULL CHECK(day_no>0),
          period_id bigint NOT NULL, transaction_id bigint NOT NULL UNIQUE,
          PRIMARY KEY(term_id,day_no),
          FOREIGN KEY(guild_id,term_id) REFERENCES career_terms(guild_id,id),
          FOREIGN KEY(guild_id,period_id) REFERENCES budget_periods(guild_id,id),
          FOREIGN KEY(guild_id,transaction_id) REFERENCES financial_transactions(guild_id,id)
        );
        CREATE TABLE career_events (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          guild_id bigint NOT NULL REFERENCES guilds(id), actor numeric(20) NOT NULL,
          action varchar(20) NOT NULL, details jsonb NOT NULL, occurred_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE FUNCTION career_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_TABLE_NAME='career_terms' AND TG_OP='UPDATE' THEN
            IF OLD.ended_at IS NULL AND NEW.ended_at IS NOT NULL
              AND (to_jsonb(OLD)-'ended_at')=(to_jsonb(NEW)-'ended_at') THEN RETURN NEW; END IF;
          END IF;
          RAISE EXCEPTION 'Immutable employment history' USING ERRCODE='check_violation';
        END $$;
    """)
    for table in ("career_terms", "career_payments", "career_events"):
        op.execute(f"CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION career_immutable()")
        op.execute(f"CREATE TRIGGER immutable_all BEFORE TRUNCATE ON {table} FOR EACH STATEMENT EXECUTE FUNCTION career_immutable()")
    op.execute("""
        CREATE FUNCTION career_validate() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
          tx financial_transactions%ROWTYPE;
          hire career_terms%ROWTYPE;
          pay career_payments%ROWTYPE;
          amount bigint;
          ref bigint;
        BEGIN
          IF TG_TABLE_NAME='financial_transactions' THEN ref:=NEW.id;
          ELSIF TG_TABLE_NAME='career_payments' THEN ref:=NEW.transaction_id;
          ELSE ref:=NEW.fee_tx; END IF;
          IF ref IS NULL THEN RETURN NULL; END IF;
          SELECT * INTO STRICT tx FROM financial_transactions WHERE id=ref;
          IF tx.kind='SALARY' AND TG_TABLE_NAME <> 'career_terms' THEN
            SELECT * INTO STRICT pay FROM career_payments WHERE transaction_id=ref;
            SELECT * INTO STRICT hire FROM career_terms WHERE id=pay.term_id;
            amount:=hire.daily;
            IF tx.idempotency_key <> 'salary:'||hire.id||':'||pay.day_no
              OR tx.created_at < hire.started_at + pay.day_no * interval '24 hours'
              OR hire.ended_at < hire.started_at + pay.day_no * interval '24 hours'
              OR NOT EXISTS (SELECT 1 FROM budget_periods b JOIN budget_articles a ON a.period_id=b.id
                  WHERE b.id=pay.period_id AND a.code='payroll' AND tx.created_at>=b.start_at AND tx.created_at<b.end_at
                  AND a.spent=(SELECT sum(h.daily) FROM career_payments p JOIN career_terms h ON p.term_id=h.id
                               WHERE p.period_id=b.id))
            THEN RAISE EXCEPTION 'Invalid payroll period or amount' USING ERRCODE='check_violation'; END IF;
          ELSIF tx.kind='CAREER_FEE' AND TG_TABLE_NAME <> 'career_payments' THEN
            SELECT * INTO STRICT hire FROM career_terms WHERE fee_tx=ref;
            amount:=-hire.fee;
            IF tx.idempotency_key <> 'career_fee:'||hire.request_key OR tx.actor_citizen_id IS DISTINCT FROM hire.citizen_id
            THEN RAISE EXCEPTION 'Invalid career fee' USING ERRCODE='check_violation'; END IF;
          ELSE RAISE EXCEPTION 'Wrong career transaction' USING ERRCODE='check_violation'; END IF;
          IF tx.entry_count<>2 OR NOT EXISTS (
            SELECT 1 FROM ledger_entries e JOIN financial_accounts a ON a.id=e.account_id
            WHERE e.transaction_id=ref AND a.kind='PERSONAL' AND a.citizen_id=hire.citizen_id AND e.delta=amount
          ) OR NOT EXISTS (
            SELECT 1 FROM ledger_entries e JOIN financial_accounts a ON a.id=e.account_id
            WHERE e.transaction_id=ref AND a.kind='TREASURY' AND e.delta=-amount
          ) THEN RAISE EXCEPTION 'Invalid career posting' USING ERRCODE='check_violation'; END IF;
          RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER career_post AFTER INSERT ON financial_transactions
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.kind IN ('SALARY','CAREER_FEE'))
          EXECUTE FUNCTION career_validate();
        CREATE CONSTRAINT TRIGGER career_pay AFTER INSERT ON career_payments
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION career_validate();
        CREATE CONSTRAINT TRIGGER career_fee AFTER INSERT ON career_terms
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION career_validate();
    """)


def downgrade():
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM career_terms) OR EXISTS(SELECT FROM career_events)
                  THEN RAISE EXCEPTION 'Employment history must be retained'; END IF; END $$""")
    op.execute("DROP TRIGGER career_post ON financial_transactions")
    op.execute("DROP TABLE career_events, career_payments, career_terms, careers, career_catalogs")
    op.execute("DROP FUNCTION career_validate(), career_immutable()")
    _kinds(False)
