"""Smaller rewards, roll progress and certified imports/collectibles."""
from alembic import op

revision = "0057_external_market"
down_revision = "0056_quick_jobs"
branch_labels = depends_on = None


def _kinds(enabled):
    base = "'GENESIS','STARTER_GRANT','TRANSFER','NPC_PAYOUT','COMPANY_FEE','ORDER_FUND','ORDER_SETTLE','ORDER_REFUND'"
    excluded = ("'ASSET_PURCHASE','ASSET_RESALE','STATE_CONTRACT_PAYOUT','PRIVATE_JOB_FUND','PRIVATE_JOB_PAY',"
                "'PRIVATE_JOB_REFUND','COURT_FINE_HOLD','COURT_FINE_REFUND','COURT_FINE_SETTLE','CAREER_FEE','SALARY',"
                "'STAFF_SALARY','D20_REWARD','D20_PENALTY'")
    if enabled:
        excluded += ",'IMPORT_PURCHASE'"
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
        ALTER TABLE dice_orders DROP CONSTRAINT dice_orders_reward_check,
          ADD CONSTRAINT dice_orders_reward_check CHECK(reward BETWEEN 1 AND 1000000);
        DELETE FROM dice_waiting;
        UPDATE dice_orders SET expires_at=now() WHERE expires_at>now();
        ALTER TABLE dice_rolls ADD COLUMN personal_progress smallint NOT NULL DEFAULT 0
          CHECK(personal_progress BETWEEN 0 AND 7),
          ADD COLUMN business_progress smallint NOT NULL DEFAULT 0 CHECK(business_progress BETWEEN 0 AND 7);
        CREATE INDEX dice_company_history ON dice_rolls(company_id,id DESC) WHERE company_id IS NOT NULL;
        CREATE INDEX dice_statistics ON dice_rolls(guild_id,rolled_at);
        CREATE TABLE external_receipts (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            guild_id bigint NOT NULL, citizen_id bigint NOT NULL, company_id bigint,
            request_key varchar(96) NOT NULL, item text NOT NULL, created_at timestamptz NOT NULL,
            expires_at timestamptz, price bigint NOT NULL, asset_id bigint UNIQUE,
            roll_id bigint UNIQUE REFERENCES dice_rolls(id), transaction_id bigint UNIQUE,
            UNIQUE(guild_id,request_key),
            FOREIGN KEY(guild_id,citizen_id) REFERENCES citizens(guild_id,id),
            FOREIGN KEY(guild_id,company_id) REFERENCES organizations(guild_id,id),
            FOREIGN KEY(guild_id,asset_id) REFERENCES assets(guild_id,id),
            FOREIGN KEY(guild_id,transaction_id) REFERENCES financial_transactions(guild_id,id),
            CHECK((roll_id IS NOT NULL AND transaction_id IS NULL AND asset_id IS NOT NULL
                    AND price=0 AND expires_at IS NOT NULL) OR
                  (roll_id IS NULL AND transaction_id IS NOT NULL AND price>0)),
            CHECK(expires_at IS NULL OR expires_at>created_at)
        );
        CREATE INDEX external_perks ON external_receipts(guild_id,citizen_id,expires_at);
        CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON external_receipts
          FOR EACH STATEMENT EXECUTE FUNCTION civitas_reject_ledger_edit();

        -- The prefix is reserved. Older state-issued titles must never switch validation paths.
        DO $$ BEGIN IF EXISTS(SELECT FROM assets WHERE issue_key LIKE 'external:%') THEN
            RAISE EXCEPTION 'Reserved external asset key already in use'; END IF; END $$;
        ALTER TABLE assets DROP CONSTRAINT ck_assets_price, ADD CONSTRAINT ck_assets_price
          CHECK(price>0 OR (price=0 AND issue_key LIKE 'external:%'));
        DROP TRIGGER assets_validate_title ON assets;
        CREATE CONSTRAINT TRIGGER assets_validate_title AFTER INSERT OR UPDATE ON assets
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.issue_key NOT LIKE 'external:%')
          EXECUTE FUNCTION civitas_validate_asset_event();

        CREATE FUNCTION validate_external_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE rec external_receipts%ROWTYPE; property assets%ROWTYPE; buyer bigint;
        BEGIN
          IF TG_TABLE_NAME='assets' THEN
            SELECT * INTO rec FROM external_receipts WHERE asset_id=NEW.id;
          ELSIF TG_TABLE_NAME='financial_transactions' THEN
            SELECT * INTO rec FROM external_receipts WHERE transaction_id=NEW.id;
          ELSE rec:=NEW;
          END IF;
          IF rec.id IS NULL THEN RAISE EXCEPTION 'Missing external receipt' USING ERRCODE='check_violation'; END IF;
          IF rec.roll_id IS NOT NULL THEN
            IF NOT EXISTS (SELECT FROM dice_rolls r JOIN dice_orders d ON d.id=r.order_id
              WHERE r.id=rec.roll_id AND r.guild_id=rec.guild_id AND r.citizen_id=rec.citizen_id
                AND r.company_id IS NOT DISTINCT FROM rec.company_id AND r.won AND d.tier>=2
                AND r.rolled_at=rec.created_at AND rec.request_key='prize:'||r.id) THEN
              RAISE EXCEPTION 'Invalid prize' USING ERRCODE='check_violation';
            END IF;
          ELSIF NOT EXISTS (
            SELECT FROM financial_transactions t
            JOIN ledger_entries x ON x.transaction_id=t.id AND x.delta=-rec.price
            JOIN financial_accounts a ON a.id=x.account_id
            JOIN ledger_entries y ON y.transaction_id=t.id AND y.delta=rec.price
            JOIN financial_accounts b ON b.id=y.account_id AND b.kind='ISSUER'
            WHERE t.id=rec.transaction_id AND t.kind='IMPORT_PURCHASE' AND t.entry_count=2
              AND t.idempotency_key=rec.request_key AND t.actor_citizen_id=rec.citizen_id
              AND t.reason=rec.item AND t.created_at=rec.created_at
              AND ((rec.company_id IS NULL AND a.kind='PERSONAL' AND a.citizen_id=rec.citizen_id)
                OR (a.kind='COMPANY' AND a.organization_id=rec.company_id AND EXISTS
                   (SELECT FROM organizations WHERE id=rec.company_id AND owner_citizen_id=rec.citizen_id)))
          ) THEN RAISE EXCEPTION 'Invalid import payment' USING ERRCODE='check_violation';
          END IF;
          IF rec.asset_id IS NOT NULL THEN
            SELECT * INTO STRICT property FROM assets WHERE id=rec.asset_id;
            SELECT buyer_citizen_id INTO buyer FROM asset_resales
              WHERE asset_id=rec.asset_id AND status='COMPLETED' ORDER BY id DESC LIMIT 1;
            IF property.issue_key <> 'external:'||rec.request_key OR property.price<>rec.price
               OR property.status<>'SOLD' OR property.created_at<>rec.created_at
               OR property.issue_reason<>rec.item OR property.issued_by_citizen_id<>rec.citizen_id
               OR property.owner_citizen_id IS DISTINCT FROM coalesce(buyer,rec.citizen_id)
               OR EXISTS(SELECT FROM asset_transfers WHERE asset_id=rec.asset_id) THEN
              RAISE EXCEPTION 'Invalid external asset' USING ERRCODE='check_violation';
            END IF;
          END IF;
          RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER external_titles AFTER INSERT OR UPDATE ON assets
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.issue_key LIKE 'external:%')
          EXECUTE FUNCTION validate_external_receipt();
        CREATE CONSTRAINT TRIGGER external_payments AFTER INSERT ON financial_transactions
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.kind='IMPORT_PURCHASE')
          EXECUTE FUNCTION validate_external_receipt();
        CREATE CONSTRAINT TRIGGER external_proof AFTER INSERT ON external_receipts
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION validate_external_receipt()
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN IF EXISTS(SELECT FROM external_receipts) OR EXISTS(
          SELECT FROM dice_rolls r JOIN dice_orders d ON d.id=r.order_id
          WHERE d.reward%8<>0 OR r.personal_progress<>0 OR r.business_progress<>0)
          THEN RAISE EXCEPTION 'Cannot discard market history'; END IF; END $$;
        DROP TRIGGER external_titles ON assets;
        DROP TRIGGER external_payments ON financial_transactions;
        DROP TABLE external_receipts;
        DROP FUNCTION validate_external_receipt();
        DROP TRIGGER assets_validate_title ON assets;
        CREATE CONSTRAINT TRIGGER assets_validate_title AFTER INSERT OR UPDATE ON assets
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION civitas_validate_asset_event();
        ALTER TABLE assets DROP CONSTRAINT ck_assets_price, ADD CONSTRAINT ck_assets_price CHECK(price>0);
        DROP INDEX dice_statistics,dice_company_history;
        ALTER TABLE dice_rolls DROP COLUMN personal_progress,DROP COLUMN business_progress;
        DELETE FROM dice_waiting WHERE order_id IN (SELECT id FROM dice_orders WHERE reward%8<>0);
        DELETE FROM dice_orders WHERE reward%8<>0;
        ALTER TABLE dice_orders DROP CONSTRAINT dice_orders_reward_check,
          ADD CONSTRAINT dice_orders_reward_check CHECK(reward>0 AND reward%8=0)
    """)
    _kinds(False)
