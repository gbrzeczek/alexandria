"""metadata enrichment and covers

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-29 21:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "metadata_cache",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    with op.batch_alter_table("metadata_cache", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_metadata_cache_provider"), ["provider"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_metadata_cache_expires_at"), ["expires_at"], unique=False
        )

    with op.batch_alter_table("book_assets", schema=None) as batch_op:
        batch_op.add_column(sa.Column("cover_color", sa.String(length=7), nullable=True))
        batch_op.add_column(sa.Column("cover_version", sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column("cover_source", sa.String(length=32), nullable=True))

    with op.batch_alter_table("books", schema=None) as batch_op:
        batch_op.add_column(sa.Column("publisher", sa.String(length=512), nullable=True))
        batch_op.add_column(
            sa.Column("metadata_sources", sa.Text(), nullable=False, server_default="{}")
        )
        batch_op.add_column(sa.Column("enriched_at", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("result_json", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.drop_column("result_json")
    with op.batch_alter_table("books", schema=None) as batch_op:
        batch_op.drop_column("enriched_at")
        batch_op.drop_column("metadata_sources")
        batch_op.drop_column("publisher")
    with op.batch_alter_table("book_assets", schema=None) as batch_op:
        batch_op.drop_column("cover_source")
        batch_op.drop_column("cover_version")
        batch_op.drop_column("cover_color")
    with op.batch_alter_table("metadata_cache", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_metadata_cache_expires_at"))
        batch_op.drop_index(batch_op.f("ix_metadata_cache_provider"))
    op.drop_table("metadata_cache")
