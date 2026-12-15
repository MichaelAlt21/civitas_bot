"""Time capsules open after actual presidential inaugurations."""

from alembic import op

revision = "0050_capsules"
down_revision = "0049_chronicle"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE time_capsules (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            guild_id bigint NOT NULL,
            author_id bigint NOT NULL,
            request_key varchar(80) NOT NULL,
            sealed_at timestamptz NOT NULL,
            wait_terms smallint NOT NULL CHECK (wait_terms BETWEEN 1 AND 9),
            body varchar(600),
            withdrawn_by bigint, withdrawn_at timestamptz,
            UNIQUE (guild_id, request_key),
            FOREIGN KEY (guild_id, author_id) REFERENCES citizens(guild_id, id),
            FOREIGN KEY (guild_id, withdrawn_by) REFERENCES citizens(guild_id, id),
            CHECK ((withdrawn_at IS NULL AND withdrawn_by IS NULL AND body IS NOT NULL AND length(trim(body))>0)
                OR (withdrawn_at IS NOT NULL AND withdrawn_by IS NOT NULL AND body IS NULL))
        );
        CREATE INDEX capsule_shelf ON time_capsules(guild_id, id DESC) WHERE withdrawn_at IS NULL;
        CREATE FUNCTION protect_capsule() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP='UPDATE' AND OLD.withdrawn_at IS NULL AND NEW.withdrawn_at IS NOT NULL
                AND to_jsonb(OLD)-'withdrawn_by'-'withdrawn_at'-'body' =
                    to_jsonb(NEW)-'withdrawn_by'-'withdrawn_at'-'body'
            THEN RETURN NEW; END IF;
            RAISE EXCEPTION 'Immutable time capsule' USING ERRCODE='check_violation';
        END $$;
        CREATE TRIGGER sealed_capsule BEFORE UPDATE OR DELETE ON time_capsules
            FOR EACH ROW EXECUTE FUNCTION protect_capsule();
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM time_capsules) THEN
                RAISE EXCEPTION 'Time capsules must be retained';
            END IF;
        END $$;
        DROP TABLE time_capsules;
        DROP FUNCTION protect_capsule();
    """)
