"""Capture session-relative monotonic event time without fabricating old samples."""

import sqlalchemy as sa
from alembic import op

revision = "0003_event_timing"
down_revision = "0002_render_backends"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = sa.inspect(op.get_bind()).get_columns("admin_conversation_events")
    if "elapsed_ms" not in {column["name"] for column in columns}:
        with op.batch_alter_table("admin_conversation_events") as batch:
            batch.add_column(sa.Column("elapsed_ms", sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("admin_conversation_events") as batch:
        batch.drop_column("elapsed_ms")
