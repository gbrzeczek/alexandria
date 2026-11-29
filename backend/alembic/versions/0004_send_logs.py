"""send to kindle: richer send logs

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29 23:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("send_logs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("recipient", sa.String(length=320), nullable=True))
        batch_op.add_column(
            sa.Column("compressed", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(sa.Column("job_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_send_logs_job_id_jobs", "jobs", ["job_id"], ["id"], ondelete="SET NULL"
        )
        batch_op.create_index(
            batch_op.f("ix_send_logs_kindle_target_id"), ["kindle_target_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("send_logs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_send_logs_kindle_target_id"))
        batch_op.drop_constraint("fk_send_logs_job_id_jobs", type_="foreignkey")
        batch_op.drop_column("job_id")
        batch_op.drop_column("compressed")
        batch_op.drop_column("recipient")
