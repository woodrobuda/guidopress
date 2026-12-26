"""AI provenance on content revisions

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-05 09:30:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ADD COLUMN with a server default does not fire the append-only UPDATE trigger; existing rows read "human".
    with op.batch_alter_table("content_revisions", schema=None) as b:
        b.add_column(sa.Column("provenance", sa.String(length=30), server_default="human", nullable=False))
        b.add_column(sa.Column("ai_model", sa.String(length=200), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("content_revisions", schema=None) as b:
        b.drop_column("ai_model")
        b.drop_column("provenance")
