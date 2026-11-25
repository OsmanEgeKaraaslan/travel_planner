"""Place popularity (Wikidata sitelink count) and attributed Commons image; additive only."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007_catalogue"
down_revision = "0006_execution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "places",
        sa.Column("popularity", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("places", sa.Column("image", JSONB(), nullable=True))
    op.create_check_constraint("place_popularity", "places", "popularity BETWEEN 0 AND 10000")
    op.create_index("ix_places_popularity", "places", ["popularity"])


def downgrade() -> None:
    op.drop_index("ix_places_popularity", table_name="places")
    op.drop_constraint("place_popularity", "places", type_="check")
    op.drop_column("places", "image")
    op.drop_column("places", "popularity")
