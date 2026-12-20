"""Open admission by default and retain explicit revocations from the audit trail."""

from alembic import op

revision = "0054_open_admission"
down_revision = "0053_campaigns"
branch_labels = depends_on = None


def upgrade():
    op.execute("LOCK TABLE admission_rosters IN ACCESS EXCLUSIVE MODE")
    op.execute("ALTER TABLE admitted_users ADD COLUMN allowed boolean NOT NULL DEFAULT true")
    # Old revocations removed the row. The roster lock serialized edits, so
    # audit IDs order decisions even when their wall-clock timestamps coincide.
    op.execute("""
        INSERT INTO admitted_users (discord_guild_id, discord_user_id, allowed)
        SELECT discord_guild_id, target_discord_user_id, allowed
        FROM (
            SELECT DISTINCT ON (discord_guild_id, target_discord_user_id)
                discord_guild_id, target_discord_user_id, allowed
            FROM admission_audit_events
            ORDER BY discord_guild_id, target_discord_user_id, id DESC
        ) AS latest
        WHERE NOT allowed
        ON CONFLICT (discord_guild_id, discord_user_id) DO UPDATE SET allowed = false
    """)


def downgrade():
    op.execute("LOCK TABLE admission_rosters IN ACCESS EXCLUSIVE MODE")
    op.execute("DELETE FROM admitted_users WHERE NOT allowed")
    op.drop_column("admitted_users", "allowed")
