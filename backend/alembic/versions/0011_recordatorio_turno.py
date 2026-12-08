"""Vincula los nuevos recordatorios a su turno."""

import sqlalchemy as sa
from alembic import op

revision = "0011_recordatorio_turno"
down_revision = "0010_patologia_apigen"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notificacion", sa.Column("turno_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_notificacion_turno", "notificacion", "turno", ["turno_id"], ["id"])
    op.create_index("ix_notificacion_turno_id", "notificacion", ["turno_id"])


def downgrade() -> None:
    op.drop_index("ix_notificacion_turno_id", table_name="notificacion")
    op.drop_constraint("fk_notificacion_turno", "notificacion", type_="foreignkey")
    op.drop_column("notificacion", "turno_id")
