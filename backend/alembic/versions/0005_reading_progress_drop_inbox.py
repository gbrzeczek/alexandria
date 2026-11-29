"""reading progress on books, drop unused library inbox_path

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-30 00:05:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("books", schema=None) as batch_op:
        batch_op.add_column(sa.Column("reading_progress", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("reading_cfi", sa.String(length=512), nullable=True))
    with op.batch_alter_table("libraries", schema=None) as batch_op:
        batch_op.drop_column("inbox_path")


def downgrade() -> None:
    with op.batch_alter_table("libraries", schema=None) as batch_op:
        batch_op.add_column(sa.Column("inbox_path", sa.String(length=1024), nullable=True))
    with op.batch_alter_table("books", schema=None) as batch_op:
        batch_op.drop_column("reading_cfi")
        batch_op.drop_column("reading_progress")
