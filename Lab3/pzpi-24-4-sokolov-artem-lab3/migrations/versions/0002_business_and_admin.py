from alembic import op
import sqlalchemy as sa

revision = "0002_business_admin"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("role", sa.String(16), server_default="observer", nullable=False))
    op.add_column("users", sa.Column("password_hash", sa.String(96)))
    op.create_check_constraint("ck_user_role", "users", "role IN ('admin', 'operator', 'participant', 'observer')")
    op.add_column("nodes", sa.Column("key_hash", sa.String(64)))
    op.add_column("runs", sa.Column("finished_at", sa.DateTime(timezone=True)))
    op.add_column("runs", sa.Column("finish_reason", sa.String(16)))
    op.create_check_constraint(
        "ck_run_finish", "runs",
        "(finished_at IS NULL AND finish_reason IS NULL) OR "
        "(finished_at BETWEEN started_at AND deadline_at AND "
        "finish_reason IS NOT NULL AND finish_reason IN ('criteria_met', 'timeout'))",
    )
    op.add_column("deliveries", sa.Column("simulated_offline", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("delivery_events", sa.Column("late", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.execute(
        "UPDATE delivery_events AS e SET late = true FROM runs AS r "
        "WHERE e.run_id = r.id AND e.ingested_at > r.deadline_at"
    )
    op.create_table(
        "audit_entries",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_role", sa.String(16), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("target_type", sa.String(20), nullable=False),
        sa.Column("target_id", sa.BigInteger(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
    )
    op.create_index("ix_audit_target", "audit_entries", ["target_type", "target_id", "id"])


def downgrade():
    op.drop_table("audit_entries")
    op.drop_column("delivery_events", "late")
    op.drop_column("deliveries", "simulated_offline")
    op.drop_constraint("ck_run_finish", "runs")
    op.drop_column("runs", "finish_reason")
    op.drop_column("runs", "finished_at")
    op.drop_column("nodes", "key_hash")
    op.drop_constraint("ck_user_role", "users")
    op.drop_column("users", "password_hash")
    op.drop_column("users", "role")

