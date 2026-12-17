"""Private interiors and revocable visits follow the current personal title."""

from alembic import op

revision = "0052_residences"
down_revision = "0051_festivals"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE SEQUENCE residence_version;
        CREATE TABLE residences (
            guild_id bigint NOT NULL,
            home_id bigint PRIMARY KEY,
            theme text NOT NULL DEFAULT 'amber' CHECK (theme IN ('amber','jade','blue')),
            revision bigint NOT NULL DEFAULT nextval('residence_version'),
            UNIQUE (guild_id, home_id),
            FOREIGN KEY (guild_id, home_id) REFERENCES assets(guild_id, id)
        );
        CREATE TABLE residence_displays (
            guild_id bigint NOT NULL,
            home_id bigint NOT NULL,
            slot smallint NOT NULL CHECK (slot BETWEEN 1 AND 3),
            item_id bigint NOT NULL UNIQUE CHECK (item_id <> home_id),
            PRIMARY KEY (home_id, slot),
            FOREIGN KEY (guild_id, home_id) REFERENCES residences(guild_id, home_id) ON DELETE CASCADE,
            FOREIGN KEY (guild_id, item_id) REFERENCES assets(guild_id, id)
        );
        CREATE TABLE residence_guests (
            guild_id bigint NOT NULL,
            home_id bigint NOT NULL,
            guest_id bigint NOT NULL,
            seen boolean NOT NULL DEFAULT false,
            PRIMARY KEY (home_id, guest_id),
            FOREIGN KEY (guild_id, home_id) REFERENCES residences(guild_id, home_id) ON DELETE CASCADE,
            FOREIGN KEY (guild_id, guest_id) REFERENCES citizens(guild_id, id)
        );
        CREATE INDEX residence_visits ON residence_guests(guild_id, guest_id);

        INSERT INTO residences(guild_id, home_id)
            SELECT guild_id, id FROM assets WHERE kind='housing' AND owner_citizen_id IS NOT NULL;

        CREATE FUNCTION reset_residence_on_sale() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.kind='housing' THEN
                DELETE FROM residences WHERE home_id=NEW.id;
                IF NEW.owner_citizen_id IS NOT NULL THEN
                    INSERT INTO residences(guild_id, home_id) VALUES (NEW.guild_id, NEW.id);
                END IF;
            ELSE
                -- Same lock order as furnishing: residence before its display rows.
                UPDATE residences SET revision=nextval('residence_version')
                    WHERE home_id=(SELECT home_id FROM residence_displays WHERE item_id=NEW.id);
                DELETE FROM residence_displays WHERE item_id=NEW.id;
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER residence_title_change AFTER UPDATE OF owner_citizen_id ON assets
            FOR EACH ROW WHEN (NEW.owner_citizen_id IS DISTINCT FROM OLD.owner_citizen_id)
            EXECUTE FUNCTION reset_residence_on_sale();
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM residence_guests) OR EXISTS(SELECT FROM residence_displays)
               OR EXISTS(SELECT FROM residences WHERE theme <> 'amber') THEN
                RAISE EXCEPTION 'Active residence settings must be retained';
            END IF;
        END $$;
        DROP TRIGGER residence_title_change ON assets;
        DROP FUNCTION reset_residence_on_sale();
        DROP TABLE residence_guests, residence_displays, residences;
        DROP SEQUENCE residence_version;
    """)
