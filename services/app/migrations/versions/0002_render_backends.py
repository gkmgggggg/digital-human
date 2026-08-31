"""Add per-avatar render backend routing metadata."""

import sqlalchemy as sa
from alembic import op

revision = "0002_render_backends"
down_revision = "0001_admin_mvp"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    resource_columns = {column["name"] for column in inspector.get_columns("admin_resources")}
    if "render_backend" not in resource_columns:
        with op.batch_alter_table("admin_resources") as batch:
            batch.add_column(
                sa.Column(
                    "render_backend",
                    sa.String(length=32),
                    nullable=False,
                    server_default="musetalk",
                )
            )

    inspector = sa.inspect(bind)
    conversation_columns = {
        column["name"] for column in inspector.get_columns("admin_conversations")
    }
    indexes = {index["name"] for index in inspector.get_indexes("admin_conversations")}
    with op.batch_alter_table("admin_conversations") as batch:
        if "render_backend" not in conversation_columns:
            batch.add_column(
                sa.Column(
                    "render_backend",
                    sa.String(length=32),
                    nullable=False,
                    server_default="musetalk",
                )
            )
        if "ix_admin_conversations_render_backend" not in indexes:
            batch.create_index("ix_admin_conversations_render_backend", ["render_backend"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    conversation_columns = {
        column["name"] for column in inspector.get_columns("admin_conversations")
    }
    indexes = {index["name"] for index in inspector.get_indexes("admin_conversations")}
    with op.batch_alter_table("admin_conversations") as batch:
        if "ix_admin_conversations_render_backend" in indexes:
            batch.drop_index("ix_admin_conversations_render_backend")
        if "render_backend" in conversation_columns:
            batch.drop_column("render_backend")
    resource_columns = {
        column["name"] for column in sa.inspect(bind).get_columns("admin_resources")
    }
    if "render_backend" in resource_columns:
        with op.batch_alter_table("admin_resources") as batch:
            batch.drop_column("render_backend")
