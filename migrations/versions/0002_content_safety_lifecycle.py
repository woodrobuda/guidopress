"""content safety lifecycle: live flag, review cycle, safety recalls

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-01 22:30:00
"""

import sqlalchemy as sa
from alembic import op

import guidopress.models

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TS = guidopress.models.UTCDateTime()


def upgrade() -> None:
    with op.batch_alter_table("content_items", schema=None) as b:
        b.add_column(sa.Column("is_live", sa.Boolean(), server_default=sa.false(), nullable=False))
        b.add_column(sa.Column("review_due_at", TS, nullable=True))
        b.add_column(sa.Column("last_reviewed_at", TS, nullable=True))
        b.add_column(sa.Column("last_reviewed_by", sa.String(length=255), nullable=True))
        b.add_column(sa.Column("needs_rereview", sa.Boolean(), server_default=sa.false(), nullable=False))
        b.add_column(sa.Column("rereview_reason", sa.String(length=500), nullable=True))
        b.create_index(b.f("ix_content_items_is_live"), ["is_live"], unique=False)
        b.create_index(b.f("ix_content_items_review_due_at"), ["review_due_at"], unique=False)
    # Existing published items stay visible; they enter the review queue (no review date recorded yet).
    op.execute(sa.text("UPDATE content_items SET is_live = :t, needs_rereview = :t WHERE status = 'published'").bindparams(t=True))

    op.create_table(
        "content_recalls",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("slug", sa.String(length=180), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("recalled_by", sa.String(length=255), nullable=False),
        sa.Column("recalled_at", TS, nullable=False),
        sa.ForeignKeyConstraint(["item_id"], ["content_items.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("content_recalls", schema=None) as b:
        b.create_index(b.f("ix_content_recalls_item_id"), ["item_id"], unique=False)
        b.create_index(b.f("ix_content_recalls_slug"), ["slug"], unique=False)
        b.create_index(b.f("ix_content_recalls_recalled_at"), ["recalled_at"], unique=False)

    if op.get_bind().dialect.name == "postgresql":
        # guidopress_block_mutation() is created in 0001.
        op.execute(
            "CREATE TRIGGER content_recalls_append_only BEFORE UPDATE OR DELETE ON content_recalls "
            "FOR EACH ROW EXECUTE FUNCTION guidopress_block_mutation();"
        )
        op.execute(
            "CREATE TRIGGER content_recalls_no_truncate BEFORE TRUNCATE ON content_recalls "
            "FOR EACH STATEMENT EXECUTE FUNCTION guidopress_block_mutation();"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS content_recalls_append_only ON content_recalls")
        op.execute("DROP TRIGGER IF EXISTS content_recalls_no_truncate ON content_recalls")
    with op.batch_alter_table("content_recalls", schema=None) as b:
        b.drop_index(b.f("ix_content_recalls_recalled_at"))
        b.drop_index(b.f("ix_content_recalls_slug"))
        b.drop_index(b.f("ix_content_recalls_item_id"))
    op.drop_table("content_recalls")
    with op.batch_alter_table("content_items", schema=None) as b:
        b.drop_index(b.f("ix_content_items_review_due_at"))
        b.drop_index(b.f("ix_content_items_is_live"))
        b.drop_column("rereview_reason")
        b.drop_column("needs_rereview")
        b.drop_column("last_reviewed_by")
        b.drop_column("last_reviewed_at")
        b.drop_column("review_due_at")
        b.drop_column("is_live")
