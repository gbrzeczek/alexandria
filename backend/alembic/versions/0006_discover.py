"""discover: open catalogue sources, their entries and full-text index; books.source_ref

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-30 00:06:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    sources = op.create_table(
        "discover_sources",
        sa.Column("name", sa.String(length=64), primary_key=True),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("config_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("synced_at", sa.DateTime(), nullable=True),
        sa.Column("etag", sa.String(length=200), nullable=True),
        sa.Column("entry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
    )
    op.bulk_insert(
        sources,
        [
            {
                "name": "wolnelektury",
                "label": "Wolne Lektury",
                "kind": "wolnelektury",
                "enabled": True,
                "config_json": "{}",
                "entry_count": 0,
            },
            {
                "name": "gutenberg",
                "label": "Project Gutenberg",
                "kind": "gutenberg",
                "enabled": True,
                "config_json": "{}",
                "entry_count": 0,
            },
        ],
    )
    op.create_table(
        "discover_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "source",
            sa.String(length=64),
            sa.ForeignKey("discover_sources.name", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_id", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=1024), nullable=False),
        sa.Column("author", sa.String(length=1024), nullable=True),
        sa.Column("author_death_year", sa.Integer(), nullable=True),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("isbn", sa.String(length=32), nullable=True),
        sa.Column("subjects", sa.Text(), nullable=True),
        sa.Column("license", sa.String(length=200), nullable=True),
        sa.Column("cover_url", sa.String(length=1024), nullable=True),
        sa.Column("cover_color", sa.String(length=7), nullable=True),
        sa.Column("formats_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("detail_url", sa.String(length=1024), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("source", "source_id", name="uq_discover_source_id"),
    )
    op.create_index("ix_discover_entries_source", "discover_entries", ["source"])
    op.create_index("ix_discover_entries_language", "discover_entries", ["language"])
    # Same folding as books_fts: text is diacritic-folded in Python before indexing.
    op.execute(
        "CREATE VIRTUAL TABLE discover_fts USING fts5("
        "title, author, subjects, tokenize = 'unicode61 remove_diacritics 2')"
    )
    with op.batch_alter_table("books", schema=None) as batch_op:
        batch_op.add_column(sa.Column("source_ref", sa.String(length=200), nullable=True))
        batch_op.create_index("ix_books_source_ref", ["source_ref"])


def downgrade() -> None:
    with op.batch_alter_table("books", schema=None) as batch_op:
        batch_op.drop_index("ix_books_source_ref")
        batch_op.drop_column("source_ref")
    op.execute("DROP TABLE IF EXISTS discover_fts")
    op.drop_index("ix_discover_entries_language", table_name="discover_entries")
    op.drop_index("ix_discover_entries_source", table_name="discover_entries")
    op.drop_table("discover_entries")
    op.drop_table("discover_sources")
