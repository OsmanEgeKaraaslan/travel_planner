"""Owned planning proposals and immutable trip revisions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005_planning"
down_revision = "0004_agent"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plan_proposals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("principal_id", sa.Uuid(), sa.ForeignKey("principals.id"), nullable=False),
        sa.Column("destination_id", sa.Uuid(), sa.ForeignKey("destinations.id"), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_plan_proposals_principal_id", "plan_proposals", ["principal_id"])
    op.create_index("ix_plan_proposals_expires_at", "plan_proposals", ["expires_at"])
    op.create_table(
        "itineraries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("principal_id", sa.Uuid(), sa.ForeignKey("principals.id"), nullable=False),
        sa.Column("destination_id", sa.Uuid(), sa.ForeignKey("destinations.id"), nullable=False),
        sa.Column("latest_revision", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("latest_revision >= 1", name="itinerary_revision_positive"),
        sa.UniqueConstraint("id", "principal_id", name="itinerary_owner_key"),
    )
    op.create_index("ix_itineraries_principal_id", "itineraries", ["principal_id"])
    op.create_table(
        "itinerary_versions",
        sa.Column("itinerary_id", sa.Uuid(), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("principal_id", sa.Uuid(), sa.ForeignKey("principals.id"), nullable=False),
        sa.Column("base_revision", sa.Integer()),
        sa.Column("proposal_id", sa.Uuid(), unique=True),
        sa.Column("save_key", sa.String(100), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.Column("diff", JSONB()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["itinerary_id", "principal_id"],
            ["itineraries.id", "itineraries.principal_id"],
            name="version_owner_fk",
        ),
        sa.UniqueConstraint("principal_id", "save_key", name="itinerary_save_key"),
        sa.CheckConstraint(
            "(revision=1 AND base_revision IS NULL) OR "
            "(revision>1 AND base_revision IS NOT NULL AND base_revision=revision-1)",
            name="version_chain",
        ),
    )
    op.create_index("ix_itinerary_versions_principal_id", "itinerary_versions", ["principal_id"])
    op.execute("""
        CREATE FUNCTION reject_itinerary_version_update() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'Itinerary versions are immutable'; END $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_itinerary_version BEFORE UPDATE ON itinerary_versions
        FOR EACH ROW EXECUTE FUNCTION reject_itinerary_version_update()
    """)
    op.execute(
        "UPDATE destinations SET coverage='planning_supported' WHERE slug='q84' AND status='active'"
    )


def downgrade() -> None:
    op.execute("UPDATE destinations SET coverage='discovery_only' WHERE slug='q84'")
    op.drop_table("itinerary_versions")
    op.execute("DROP FUNCTION reject_itinerary_version_update()")
    op.drop_table("itineraries")
    op.drop_table("plan_proposals")
