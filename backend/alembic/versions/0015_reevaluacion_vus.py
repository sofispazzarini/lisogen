"""Programación de reevaluación anual por VUS (punto 11)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0015_reevaluacion_vus"
down_revision = "0014_resultado_apigen"
branch_labels = None
depends_on = None

ESTADO_REEVALUACION = postgresql.ENUM(
    "PENDIENTE",
    "ENCOLADA",
    "CANCELADA",
    name="estado_reevaluacion_vus",
    create_type=False,
)


def upgrade() -> None:
    op.execute(
        "CREATE TYPE estado_reevaluacion_vus AS ENUM ('PENDIENTE', 'ENCOLADA', 'CANCELADA')"
    )
    op.create_table(
        "reevaluacion_vus",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "estudio_origen_id",
            sa.BigInteger(),
            sa.ForeignKey("estudio.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "exoma_id",
            sa.BigInteger(),
            sa.ForeignKey("estudio.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "patologia_id",
            sa.Integer(),
            sa.ForeignKey("patologia.id"),
            nullable=False,
        ),
        sa.Column(
            "genes_evaluados",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("programada_para", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "estado",
            ESTADO_REEVALUACION,
            nullable=False,
            server_default="PENDIENTE",
        ),
        sa.Column(
            "estudio_reevaluacion_id",
            sa.BigInteger(),
            sa.ForeignKey("estudio.id"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("procesada_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "estudio_origen_id",
            "patologia_id",
            name="uq_reevaluacion_vus_estudio_patologia",
        ),
    )
    op.create_index(
        "ix_reevaluacion_vus_pendiente",
        "reevaluacion_vus",
        ["programada_para"],
        postgresql_where=sa.text("estado = 'PENDIENTE'"),
    )
    op.create_index(
        "ix_reevaluacion_vus_estudio_reevaluacion",
        "reevaluacion_vus",
        ["estudio_reevaluacion_id"],
        postgresql_where=sa.text("estudio_reevaluacion_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_reevaluacion_vus_estudio_reevaluacion", table_name="reevaluacion_vus")
    op.drop_index("ix_reevaluacion_vus_pendiente", table_name="reevaluacion_vus")
    op.drop_table("reevaluacion_vus")
    op.execute("DROP TYPE estado_reevaluacion_vus")
