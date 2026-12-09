"""Registra la generación sin orden y el historial de cada muestra."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ENUM

revision = "0012_orden_e_historial_muestra"
down_revision = "0011_recordatorio_turno"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "generacion_sin_orden",
        sa.Column(
            "transportista_id", sa.BigInteger(),
            sa.ForeignKey("transportista.usuario_id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column("fecha", sa.Date(), primary_key=True),
        sa.Column("fallida", sa.Boolean(), nullable=False),
        sa.Column("actualizada_at", sa.DateTime(timezone=True), nullable=False),
    )
    estado_muestra = ENUM(name="estado_muestra", create_type=False)
    op.create_table(
        "muestra_estado_historial",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("muestra_id", sa.BigInteger(), sa.ForeignKey("muestra.id"), nullable=False),
        sa.Column("estado_anterior", estado_muestra, nullable=True),
        sa.Column("estado_nuevo", estado_muestra, nullable=False),
        sa.Column("usuario_id", sa.BigInteger(), sa.ForeignKey("usuario.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_muestra_estado_historial_muestra_id", "muestra_estado_historial", ["muestra_id"])


def downgrade() -> None:
    op.drop_table("muestra_estado_historial")
    op.drop_table("generacion_sin_orden")
