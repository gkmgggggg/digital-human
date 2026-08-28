"""Create the admin control-plane schema."""

from alembic import op

from dh_app.admin.models import Base

revision = "0001_admin_mvp"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
