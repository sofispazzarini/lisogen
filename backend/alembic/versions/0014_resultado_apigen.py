"""Persiste la evaluación por patología y conserva los resultados anteriores."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0014_resultado_apigen"
down_revision = "0013_seguimiento_mail"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("resultado", sa.Column("detalle", JSONB(), nullable=True))
    op.alter_column("resultado", "tipo", nullable=True)


def downgrade() -> None:
    # Un informe por patología no tiene conclusión global que pueda restaurarse.
    op.alter_column("resultado", "tipo", nullable=False)
    op.drop_column("resultado", "detalle")
