"""Registra cuándo se puede repetir el envío de una orden de Mercado Pago."""

from alembic import op

revision = "0006_envio_mercadopago"
down_revision = "0005_cancelacion_mercadopago"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE intento_mercadopago ADD COLUMN envio_reintentar_at timestamptz")
    # Los intentos anteriores a esta migración ya pudieron haberse enviado.
    op.execute("UPDATE intento_mercadopago SET envio_reintentar_at = creado_at")


def downgrade() -> None:
    op.drop_column("intento_mercadopago", "envio_reintentar_at")
