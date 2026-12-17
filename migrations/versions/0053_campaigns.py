"""Voluntary platforms and an optional link to the live external ballot."""

from alembic import op

revision = "0053_campaigns"
down_revision = "0052_residences"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE campaign_programs (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            guild_id bigint NOT NULL,
            office varchar(16) NOT NULL CHECK (office IN ('PRESIDENT','PARLIAMENT')),
            citizen_id bigint NOT NULL,
            program text NOT NULL CHECK (length(trim(program)) BETWEEN 1 AND 600),
            election_id bigint,
            FOREIGN KEY (guild_id, citizen_id) REFERENCES citizens(guild_id, id),
            FOREIGN KEY (guild_id, election_id) REFERENCES elections(guild_id, id)
        );
        CREATE UNIQUE INDEX campaign_active ON campaign_programs(guild_id, office, citizen_id)
            WHERE election_id IS NULL;
        CREATE INDEX campaign_archive ON campaign_programs(guild_id, election_id);
        CREATE TABLE election_links (
            guild_id bigint NOT NULL,
            election_id bigint PRIMARY KEY,
            actor_id bigint NOT NULL,
            source_url text NOT NULL,
            published_at timestamptz NOT NULL,
            FOREIGN KEY (guild_id, actor_id) REFERENCES citizens(guild_id, id),
            FOREIGN KEY (guild_id, election_id) REFERENCES elections(guild_id, id),
            FOREIGN KEY (guild_id, source_url) REFERENCES election_poll_sources(guild_id, source_url)
        );
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM campaign_programs) OR EXISTS(SELECT FROM election_links) THEN
                RAISE EXCEPTION 'Campaign and poll records must be retained';
            END IF;
        END $$;
        DROP TABLE election_links, campaign_programs;
    """)
