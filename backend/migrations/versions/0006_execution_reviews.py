"""Scoped mutation review and durable no-progress action keys; additive only."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006_execution"
down_revision = "0005_planning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tool_executions", sa.Column("action_key", sa.String(64), nullable=True))
    op.create_unique_constraint("distinct_run_action", "tool_executions", ["run_id", "action_key"])
    op.create_unique_constraint("run_owner_key", "agent_runs", ["id", "principal_id"])
    op.create_table(
        "mutation_reviews",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("principal_id", sa.Uuid(), sa.ForeignKey("principals.id"), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("tool", sa.String(40), nullable=False),
        sa.Column("arguments", JSONB(), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.Column("diff", JSONB(), nullable=True),
        sa.Column("action_hash", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("decision_hash", sa.String(64), nullable=True),
        sa.Column("result", JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id", "principal_id"],
            ["agent_runs.id", "agent_runs.principal_id"],
            ondelete="CASCADE",
            name="review_run_owner_fk",
        ),
        sa.UniqueConstraint("run_id", "request_hash", name="run_review_request"),
        sa.CheckConstraint("status IN ('pending','applied','rejected')", name="review_status"),
        sa.CheckConstraint(
            "tool IN ('generate_or_optimize_itinerary','save_itinerary')", name="review_tool"
        ),
        sa.CheckConstraint(
            "(status='pending' AND decision_hash IS NULL AND result IS NULL) OR "
            "(status='rejected' AND decision_hash IS NOT NULL AND result IS NULL) OR "
            "(status='applied' AND decision_hash IS NOT NULL AND result IS NOT NULL)",
            name="review_decision_state",
        ),
    )
    for column in ("principal_id", "run_id", "expires_at"):
        op.create_index(f"ix_mutation_reviews_{column}", "mutation_reviews", [column])


def downgrade() -> None:
    op.drop_table("mutation_reviews")
    op.drop_constraint("run_owner_key", "agent_runs", type_="unique")
    op.drop_constraint("distinct_run_action", "tool_executions", type_="unique")
    op.drop_column("tool_executions", "action_key")
