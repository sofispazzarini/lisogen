"""Distingue un rechazo de cancelación de una orden pendiente."""

from alembic import op

revision = "0005_cancelacion_mercadopago"
down_revision = "0004_intento_mercadopago"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE intento_mercadopago ADD COLUMN cancelacion_rechazada boolean NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.drop_column("intento_mercadopago", "cancelacion_rechazada")
