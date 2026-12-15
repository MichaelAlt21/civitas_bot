"""Versioned local holiday dates set by Discord administrators."""

from alembic import op

revision = "0051_festivals"
down_revision = "0050_capsules"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE city_holidays (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            discord_guild_id numeric(20) NOT NULL CHECK(discord_guild_id BETWEEN 1 AND 18446744073709551615),
            actor_user_id numeric(20) NOT NULL CHECK(actor_user_id BETWEEN 1 AND 18446744073709551615),
            kind varchar(20) NOT NULL CHECK(kind IN ('new_year','museum','port','lights','foundation')),
            holiday_date date CHECK(EXTRACT(YEAR FROM holiday_date) = 2000),
            previous_id bigint NOT NULL CHECK(previous_id >= 0),
            changed_at timestamptz NOT NULL,
            UNIQUE (discord_guild_id, kind, previous_id)
        );
        CREATE INDEX city_dates_at ON city_holidays(discord_guild_id, kind, changed_at DESC, id DESC);
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM city_holidays) THEN
                RAISE EXCEPTION 'Holiday history must be retained';
            END IF;
        END $$;
        DROP TABLE city_holidays;
    """)
