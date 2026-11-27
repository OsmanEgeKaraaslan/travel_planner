"""OpenStreetMap opening hours per place (volatile, never embedded); additive only."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0008_opening_hours"
down_revision = "0007_catalogue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("places", sa.Column("opening_hours", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("places", "opening_hours")
