"""Company facade history and citizen-approved monuments."""

from alembic import op

revision = "0048_districts"
down_revision = "0047_city"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE tower_designs (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            guild_id bigint NOT NULL, company_id bigint NOT NULL, actor_id bigint NOT NULL,
            facade varchar(16) NOT NULL CHECK (facade IN ('jade','amber','sapphire')),
            request_key varchar(80) NOT NULL, changed_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(guild_id,request_key),
            FOREIGN KEY(guild_id,company_id) REFERENCES organizations(guild_id,id),
            FOREIGN KEY(guild_id,actor_id) REFERENCES citizens(guild_id,id)
        );
        CREATE INDEX tower_latest ON tower_designs(company_id,id DESC);
        CREATE TABLE monuments (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            guild_id bigint NOT NULL, proposer_id bigint NOT NULL, subject_id bigint NOT NULL,
            title varchar(48) NOT NULL CHECK (length(trim(title))>0),
            inscription varchar(280) NOT NULL CHECK (length(trim(inscription))>0),
            request_key varchar(80) NOT NULL, proposed_at timestamptz NOT NULL,
            consent_at timestamptz, senator_id bigint, opened_at timestamptz,
            closed_by bigint, closed_at timestamptz,
            UNIQUE(guild_id,request_key),
            FOREIGN KEY(guild_id,proposer_id) REFERENCES citizens(guild_id,id),
            FOREIGN KEY(guild_id,subject_id) REFERENCES citizens(guild_id,id),
            FOREIGN KEY(guild_id,senator_id) REFERENCES citizens(guild_id,id),
            FOREIGN KEY(guild_id,closed_by) REFERENCES citizens(guild_id,id),
            CHECK (proposer_id <> subject_id AND senator_id NOT IN (proposer_id,subject_id)),
            CHECK ((opened_at IS NULL) = (senator_id IS NULL)),
            CHECK (opened_at IS NULL OR consent_at IS NOT NULL),
            CHECK ((closed_at IS NULL) = (closed_by IS NULL)),
            CHECK (opened_at IS NULL OR closed_by IS NULL OR closed_by=subject_id)
        );
        CREATE UNIQUE INDEX one_monument_per_citizen ON monuments(guild_id,subject_id)
            WHERE closed_at IS NULL;
        CREATE FUNCTION district_history() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_TABLE_NAME='monuments' AND TG_OP='UPDATE' THEN
                IF OLD.closed_at IS NULL AND (
                    (OLD.consent_at IS NULL AND NEW.consent_at IS NOT NULL
                        AND to_jsonb(OLD)-'consent_at'=to_jsonb(NEW)-'consent_at') OR
                    (OLD.consent_at IS NOT NULL AND OLD.opened_at IS NULL AND NEW.opened_at IS NOT NULL
                        AND to_jsonb(OLD)-'senator_id'-'opened_at'=to_jsonb(NEW)-'senator_id'-'opened_at') OR
                    (NEW.closed_at IS NOT NULL
                        AND to_jsonb(OLD)-'closed_at'-'closed_by'=to_jsonb(NEW)-'closed_at'-'closed_by')
                ) THEN RETURN NEW; END IF;
            END IF;
            RAISE EXCEPTION 'Immutable district history' USING ERRCODE='check_violation';
        END $$;
        CREATE TRIGGER fixed_towers BEFORE UPDATE OR DELETE ON tower_designs
            FOR EACH ROW EXECUTE FUNCTION district_history();
        CREATE TRIGGER fixed_monuments BEFORE UPDATE OR DELETE ON monuments
            FOR EACH ROW EXECUTE FUNCTION district_history();
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM tower_designs) OR EXISTS(SELECT FROM monuments)
            THEN RAISE EXCEPTION 'District history must be retained'; END IF;
        END $$;
        DROP TABLE tower_designs, monuments;
        DROP FUNCTION district_history();
    """)
