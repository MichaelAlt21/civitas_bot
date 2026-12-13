"""Public construction contracts and citizen newspaper."""

from alembic import op

revision = "0047_city"
down_revision = "0046_careers"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE state_contracts ADD COLUMN project varchar(20)
            CHECK (project IN ('park','theatre','observatory'));
        CREATE UNIQUE INDEX uq_city_project ON state_contracts(guild_id,project)
            WHERE project IS NOT NULL AND status <> 'CANCELLED';
        CREATE FUNCTION city_project_fixed() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.project IS DISTINCT FROM OLD.project THEN
                RAISE EXCEPTION 'Cannot reassign a public project' USING ERRCODE='check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER project_fixed BEFORE UPDATE OF project ON state_contracts
            FOR EACH ROW EXECUTE FUNCTION city_project_fixed();

        CREATE TABLE newspaper (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            guild_id bigint NOT NULL, author_id bigint NOT NULL,
            category varchar(20) NOT NULL CHECK (category IN ('news','opinion','satire','interview')),
            project varchar(20) CHECK (project IN ('park','theatre','observatory')),
            headline varchar(80) NOT NULL CHECK (length(trim(headline))>0),
            body varchar(1200) NOT NULL CHECK (length(trim(body))>0),
            request_key varchar(80) NOT NULL, published_at timestamptz NOT NULL DEFAULT now(),
            withdrawn_by numeric(20), withdrawn_at timestamptz,
            CHECK ((withdrawn_by IS NULL) = (withdrawn_at IS NULL)),
            UNIQUE (guild_id,request_key),
            FOREIGN KEY(guild_id,author_id) REFERENCES citizens(guild_id,id)
        );
        CREATE INDEX newspaper_latest ON newspaper(guild_id,id DESC) WHERE withdrawn_at IS NULL;
        CREATE FUNCTION newspaper_history() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP='UPDATE' AND OLD.withdrawn_at IS NULL AND NEW.withdrawn_at IS NOT NULL
              AND (to_jsonb(OLD)-'withdrawn_at'-'withdrawn_by')=(to_jsonb(NEW)-'withdrawn_at'-'withdrawn_by')
            THEN RETURN NEW; END IF;
            RAISE EXCEPTION 'Immutable newspaper history' USING ERRCODE='check_violation';
        END $$;
        CREATE TRIGGER newspaper_fixed BEFORE UPDATE OR DELETE ON newspaper
            FOR EACH ROW EXECUTE FUNCTION newspaper_history();
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM newspaper) OR EXISTS(SELECT FROM state_contracts WHERE project IS NOT NULL)
            THEN RAISE EXCEPTION 'City history must be retained'; END IF;
        END $$;
        DROP TABLE newspaper;
        DROP FUNCTION newspaper_history();
        DROP TRIGGER project_fixed ON state_contracts;
        DROP FUNCTION city_project_fixed();
        ALTER TABLE state_contracts DROP COLUMN project;
    """)
