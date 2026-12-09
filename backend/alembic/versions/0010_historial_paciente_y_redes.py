"""Historial de cambios del Paciente y redes de los dispositivos confiables (DECISIONES D7, T3).

- `historial_paciente`: quién cambió qué en la ficha del Paciente y sus familiares, y cuándo. El alta no
  se guarda acá: sale de `paciente.created_at` y `paciente.medico_alta_id`.
- `dispositivo_confiable.redes`: redes (IPv4 /24, IPv6 /64) desde las que el dispositivo ya ingresó con
  código verificado. Una red nueva en un dispositivo conocido vuelve a pedir el código (E7).

Revision ID: 0010_historial_paciente_y_redes
Revises: 0009_cdss_servicio_externo
Create Date: 2026-12-08
"""

from alembic import op

revision = "0010_historial_paciente_y_redes"
down_revision = "0009_cdss_servicio_externo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE historial_paciente (
          id           bigserial PRIMARY KEY,
          paciente_id  bigint NOT NULL REFERENCES paciente(id) ON DELETE CASCADE,
          usuario_id   bigint REFERENCES usuario(id) ON DELETE SET NULL,
          accion       text NOT NULL,
          detalle      text,
          created_at   timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_historial_paciente ON historial_paciente (paciente_id, created_at DESC)")
    op.execute("ALTER TABLE dispositivo_confiable ADD COLUMN redes text[] NOT NULL DEFAULT '{}'")
    # Los dispositivos ya confiables conservan la red de su último ingreso.
    op.execute(
        """
        UPDATE dispositivo_confiable
           SET redes = ARRAY[network(
                 CASE family(ultima_ip) WHEN 4 THEN set_masklen(ultima_ip, 24)
                                        ELSE set_masklen(ultima_ip, 64) END)::text]
         WHERE ultima_ip IS NOT NULL
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE dispositivo_confiable DROP COLUMN redes")
    op.execute("DROP TABLE historial_paciente")
