"""Registra la aceptación y el resultado del correo en la bandeja de salida."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ENUM

revision = "0013_seguimiento_mail"
down_revision = "0012_orden_e_historial_muestra"
branch_labels = None
depends_on = None

ESTADO = ENUM("PENDIENTE", "ENCOLADO", "ENVIADO", "FALLIDO", "HISTORICO", name="estado_mail")


def upgrade() -> None:
    ESTADO.create(op.get_bind())
    op.add_column("notificacion", sa.Column("mail_estado", ESTADO, nullable=True))
    op.add_column("notificacion", sa.Column("mail_destinatario", sa.Text(), nullable=True))
    op.add_column("notificacion", sa.Column("mail_aviso_id", sa.Text(), nullable=True))
    op.add_column("notificacion", sa.Column("mail_consultar_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("""
        UPDATE notificacion AS n
        SET mail_estado = CASE WHEN n.enviada_at IS NULL THEN 'PENDIENTE'::estado_mail
                              ELSE 'HISTORICO'::estado_mail END,
            mail_destinatario = CASE WHEN n.enviada_at IS NULL THEN u.email::text END
        FROM usuario AS u
        WHERE n.usuario_id = u.id AND n.canal = 'MAIL'
    """)
    op.create_index(
        "ix_notificacion_mail_pendiente", "notificacion", ["id"],
        postgresql_where=sa.text("mail_estado = 'PENDIENTE'"),
    )
    op.create_index(
        "ix_notificacion_mail_consulta", "notificacion", ["mail_consultar_at", "id"],
        postgresql_where=sa.text("mail_estado = 'ENCOLADO'"),
    )


def downgrade() -> None:
    # La versión anterior decide el despacho únicamente con enviada_at.
    op.execute("""
        UPDATE notificacion SET enviada_at = now()
        WHERE mail_estado IN ('ENCOLADO', 'FALLIDO') AND enviada_at IS NULL
    """)
    op.drop_index("ix_notificacion_mail_consulta", table_name="notificacion")
    op.drop_index("ix_notificacion_mail_pendiente", table_name="notificacion")
    for columna in ("mail_consultar_at", "mail_aviso_id", "mail_destinatario", "mail_estado"):
        op.drop_column("notificacion", columna)
    ESTADO.drop(op.get_bind())
