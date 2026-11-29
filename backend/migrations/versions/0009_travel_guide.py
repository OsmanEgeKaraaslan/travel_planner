"""Wikivoyage guide listings (travel relevance signal and ingestion seeds); additive."""

import sqlalchemy as sa
from alembic import op

revision = "0009_travel_guide"
down_revision = "0008_opening_hours"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guide_listings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("page", sa.String(200), nullable=False),
        sa.Column("revision", sa.String(40), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("qid", sa.String(16), nullable=True),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("hours", sa.String(200), nullable=True),
        sa.Column("price", sa.String(200), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("licence", sa.String(32), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("page", "name", name="guide_listing_identity"),
        sa.CheckConstraint("kind IN ('see','do','buy')", name="guide_listing_kind"),
    )
    op.create_index("ix_guide_listings_qid", "guide_listings", ["qid"])


def downgrade() -> None:
    op.drop_index("ix_guide_listings_qid", table_name="guide_listings")
    op.drop_table("guide_listings")
