"""Allow port and culture projects in both public contracts and newspaper stories."""

from alembic import op

revision = "0049_chronicle"
down_revision = "0048_districts"
branch_labels = depends_on = None

_ORIGINAL = "'park','theatre','observatory'"
_DISTRICTS = "'lighthouse','marina','terminal','museum','library','gallery'"


def _projects(allowed):
    for table in ("state_contracts", "newspaper"):
        name = table + "_project_check"
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"project IN ({allowed})")


def upgrade():
    _projects(f"{_ORIGINAL},{_DISTRICTS}")


def downgrade():
    # Validation rolls back the migration if a contract or story uses a new project.
    _projects(_ORIGINAL)
