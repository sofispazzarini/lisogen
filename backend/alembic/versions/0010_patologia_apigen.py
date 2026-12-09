"""Conserva la identidad de Apigen y las reservas de publicación."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0010_patologia_apigen"
down_revision = "0009_cdss_servicio_externo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("patologia", sa.Column("apigen_codigo", sa.Text()))
    op.add_column("patologia", sa.Column("apigen_grupo_id", sa.Text()))
    op.execute(
        """
        UPDATE patologia SET apigen_codigo = CASE lower(btrim(nombre))
            WHEN 'asmd' THEN 'ASMD' WHEN 'fabry' THEN 'FABRY' WHEN 'gaucher' THEN 'GAUCHER'
            WHEN 'mps 1' THEN 'MPS1' WHEN 'pompe' THEN 'POMPE' END
        """
    )
    op.create_unique_constraint("uq_patologia_apigen_codigo", "patologia", ["apigen_codigo"])
    op.create_table(
        "alta_patologia_apigen",
        sa.Column("codigo", sa.Text(), primary_key=True),
        sa.Column("grupo_id", sa.Text(), nullable=False),
        sa.Column("pedido", JSONB(), nullable=False),
        sa.Column("nombre_pendiente", sa.Text(), unique=True),
        sa.Column("patologia_id", sa.Integer(), sa.ForeignKey("patologia.id"), unique=True),
    )


def downgrade() -> None:
    op.drop_table("alta_patologia_apigen")
    op.drop_constraint("uq_patologia_apigen_codigo", "patologia", type_="unique")
    op.drop_column("patologia", "apigen_grupo_id")
    op.drop_column("patologia", "apigen_codigo")
