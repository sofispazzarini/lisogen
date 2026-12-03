"""Agrega `CDSS` al enum `servicio_externo` para auditar llamadas al Módulo 4 (DECISIONES D6).

Revision ID: 0009_cdss_servicio_externo
Revises: 0008_acceso_historia
Create Date: 2026-12-03
"""

from alembic import op

revision = "0009_cdss_servicio_externo"
down_revision = "0008_acceso_historia"
branch_labels = None
depends_on = None

_SERVICIOS_PREVIOS = (
    "'BIOINFORMATICA', 'OBRAS_SOCIALES', 'FAMILIOGRAMA', 'SNOMED', 'CUPONES', "
    "'FEDEX', 'MINISTERIO_SALUD', 'OPTIMIZACION_RUTAS', 'CHATBOT', 'MAIL'"
)


def upgrade() -> None:
    op.execute("ALTER TYPE servicio_externo ADD VALUE IF NOT EXISTS 'CDSS'")


def downgrade() -> None:
    # Postgres no permite quitar un valor de un enum: se recrea el tipo sin CDSS.
    op.execute("DELETE FROM integracion_log WHERE servicio = 'CDSS'")
    op.execute("ALTER TYPE servicio_externo RENAME TO servicio_externo_viejo")
    op.execute(f"CREATE TYPE servicio_externo AS ENUM ({_SERVICIOS_PREVIOS})")
    op.execute(
        "ALTER TABLE integracion_log ALTER COLUMN servicio TYPE servicio_externo "
        "USING servicio::text::servicio_externo"
    )
    op.execute("DROP TYPE servicio_externo_viejo")
