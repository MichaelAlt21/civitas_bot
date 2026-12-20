"""Archive unresolved cases without issuing a ruling."""

from alembic import op

revision = "0055_case_closures"
down_revision = "0054_open_admission"
branch_labels = None
depends_on = None

_TABLES = ("court_case_closures", "court_hearings", "court_act_decisions", "court_case_recusals", "court_case_substitutes")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE court_case_closures (
            case_id bigint PRIMARY KEY,
            guild_id bigint NOT NULL,
            case_filed_at timestamptz NOT NULL,
            closed_at timestamptz NOT NULL,
            operator_discord_user_id numeric(20,0) NOT NULL,
            reason text NOT NULL,
            CONSTRAINT fk_case_closures_case FOREIGN KEY (guild_id, case_id, case_filed_at)
                REFERENCES court_cases (guild_id, id, filed_at),
            CONSTRAINT ck_case_closures_time CHECK (closed_at >= case_filed_at),
            CONSTRAINT ck_case_closures_operator CHECK (operator_discord_user_id BETWEEN 1 AND 18446744073709551615),
            CONSTRAINT ck_case_closures_reason CHECK (char_length(btrim(reason)) BETWEEN 1 AND 200)
        )
    """)
    op.execute("""
        CREATE TRIGGER court_case_closures_immutable
        BEFORE UPDATE OR DELETE OR TRUNCATE ON court_case_closures
        FOR EACH STATEMENT EXECUTE FUNCTION civitas_reject_ledger_edit()
    """)
    op.execute("""
        CREATE FUNCTION civitas_guard_case_closure() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM id FROM court_cases WHERE id = NEW.case_id FOR NO KEY UPDATE;
            IF TG_TABLE_NAME = 'court_case_closures' THEN
                IF EXISTS (SELECT 1 FROM court_act_decisions WHERE case_id = NEW.case_id) THEN
                    RAISE EXCEPTION 'case already decided';
                END IF;
            ELSIF EXISTS (SELECT 1 FROM court_case_closures WHERE case_id = NEW.case_id) THEN
                RAISE EXCEPTION 'case already closed';
            END IF;
            RETURN NEW;
        END $$
    """)
    for table in _TABLES:
        event = "INSERT OR UPDATE" if table == "court_case_substitutes" else "INSERT"
        op.execute(f"""
            CREATE TRIGGER guard_case_closure BEFORE {event} ON {table}
            FOR EACH ROW EXECUTE FUNCTION civitas_guard_case_closure()
        """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM court_case_closures) THEN
                RAISE EXCEPTION 'cannot discard case closure history';
            END IF;
        END $$
    """)
    for table in _TABLES:
        op.execute(f"DROP TRIGGER guard_case_closure ON {table}")
    op.execute("DROP FUNCTION civitas_guard_case_closure()")
    op.drop_table("court_case_closures")
