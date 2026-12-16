"""Native client browser authorization and named sessions.

Revision ID: 011
Revises: 010
"""
from alembic import op
import sqlalchemy as sa

revision = "011"
down_revision = "010"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sessions", sa.Column("device_name", sa.String(100), nullable=False, server_default="Browser"))
    op.create_table(
        "device_authorizations",
        sa.Column("device_hash", sa.String(64), primary_key=True),
        sa.Column("user_hash", sa.String(64), unique=True, nullable=False),
        sa.Column("device_name", sa.String(100), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("approval_jti", sa.String, nullable=True),
    )
    op.create_index("ix_device_authorizations_expires_at", "device_authorizations", ["expires_at"])


def downgrade():
    op.drop_table("device_authorizations")
    with op.batch_alter_table("sessions") as batch:
        batch.drop_column("device_name")
