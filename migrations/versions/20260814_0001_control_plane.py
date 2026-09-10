"""Bootstrap the complete control-plane schema."""

from alembic import op

from services.api.app.domain.database import Base

revision = "20260814_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Capture the pre-existing create_all schema as the first revision."""
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(bind=op.get_bind())
