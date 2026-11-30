"""discover: OPDS catalogues (full-size cover per entry, partial flag, a default French catalogue)

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-30 00:07:00
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ELG = {
    "name": "opds-ebooksgratuits",
    "label": "Ebooks libres et gratuits",
    "kind": "opds",
    # French public-domain texts: listed for everyone, turned on by those who read French.
    "enabled": False,
    "config_json": json.dumps(
        {
            "url": "https://www.ebooksgratuits.com/opds/feed.php",
            "license": "Public-domain texts; free for non-commercial use",
        }
    ),
    "entry_count": 0,
    "partial": False,
}


def upgrade() -> None:
    with op.batch_alter_table("discover_sources", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("partial", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    with op.batch_alter_table("discover_entries", schema=None) as batch_op:
        batch_op.add_column(sa.Column("image_url", sa.String(length=1024), nullable=True))
    sources = sa.table(
        "discover_sources",
        sa.column("name", sa.String),
        sa.column("label", sa.String),
        sa.column("kind", sa.String),
        sa.column("enabled", sa.Boolean),
        sa.column("config_json", sa.Text),
        sa.column("entry_count", sa.Integer),
        sa.column("partial", sa.Boolean),
    )
    op.bulk_insert(sources, [ELG])


def downgrade() -> None:
    op.execute("DELETE FROM discover_sources WHERE kind = 'opds'")
    with op.batch_alter_table("discover_entries", schema=None) as batch_op:
        batch_op.drop_column("image_url")
    with op.batch_alter_table("discover_sources", schema=None) as batch_op:
        batch_op.drop_column("partial")
