"""Intentos de Checkout Pro en entorno de prueba."""

from alembic import op

revision = "0004_intento_mercadopago"
down_revision = "0003_solicitud_obra_social"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE intento_mercadopago (
          referencia text PRIMARY KEY,
          presupuesto_id bigint NOT NULL REFERENCES presupuesto(id),
          solicitado_por bigint NOT NULL REFERENCES usuario(id),
          monto_usd numeric(10,2) NOT NULL CHECK (monto_usd > 0),
          monto_ars numeric(16,2) NOT NULL CHECK (monto_ars > 0),
          cotizacion numeric(14,6) NOT NULL CHECK (cotizacion > 0),
          fuente_cotizacion text NOT NULL CHECK (fuente_cotizacion IN ('dolarapi', 'respaldo')),
          fecha_cotizacion timestamptz,
          solicitud jsonb NOT NULL,
          estado text NOT NULL CHECK (estado IN ('pendiente', 'acreditado', 'cerrado')),
          orden_id text UNIQUE,
          checkout_url text,
          pago_id bigint UNIQUE REFERENCES pago(id),
          creado_at timestamptz NOT NULL DEFAULT now(),
          CHECK ((estado = 'acreditado') = (pago_id IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX ux_intento_mp_pendiente ON intento_mercadopago (presupuesto_id)
        WHERE estado = 'pendiente'
    """)


def downgrade() -> None:
    op.drop_table("intento_mercadopago")
