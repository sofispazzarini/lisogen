"""Auditoría: historial de estados de Muestra y Lote, y detalle de los cambios (DECISIONES D5).

- `muestra_estado_historial` y `lote_estado_historial`: igual que `estudio_estado_historial`, una fila por
  cambio de estado con quién lo hizo (NULL = proceso automático) y cuándo. Sirven para la vista Auditoría
  y para medir en el tablero cuánto tiempo pasa cada Muestra o Lote en cada estado.
- `auditoria_acceso.detalle`: qué cambió (por ejemplo, el valor anterior y el nuevo de cada dato del
  Paciente). Las lecturas (VER_FICHA, VER_RESULTADO…) lo dejan en NULL.

Los datos existentes reciben una fila con su estado actual: la fecha real de los cambios anteriores no
se guardaba. El alta de cada Paciente sí se reconstruye completa (fecha y Médico de `paciente`).

Revision ID: 0007_auditoria_historial
Revises: 0006_familia_y_mala_calidad
Create Date: 2026-11-27
"""

from alembic import op

revision = "0007_auditoria_historial"
down_revision = "0006_familia_y_mala_calidad"
branch_labels = None
depends_on = None

MOTIVO_MIGRACION = "Estado al habilitar el historial (la fecha de los cambios anteriores no se guardaba)"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE muestra_estado_historial (
          id              bigserial PRIMARY KEY,
          muestra_id      bigint NOT NULL REFERENCES muestra(id) ON DELETE CASCADE,
          estado_anterior estado_muestra,
          estado_nuevo    estado_muestra NOT NULL,
          usuario_id      bigint REFERENCES usuario(id),
          motivo          text,
          created_at      timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_hist_muestra ON muestra_estado_historial (muestra_id, created_at)")
    op.execute(
        """
        CREATE TABLE lote_estado_historial (
          id              bigserial PRIMARY KEY,
          lote_id         bigint NOT NULL REFERENCES lote(id) ON DELETE CASCADE,
          estado_anterior estado_lote,
          estado_nuevo    estado_lote NOT NULL,
          usuario_id      bigint REFERENCES usuario(id),
          motivo          text,
          created_at      timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_hist_lote ON lote_estado_historial (lote_id, created_at)")
    op.execute("ALTER TABLE auditoria_acceso ADD COLUMN detalle jsonb")
    op.execute("CREATE INDEX ix_auditoria_entidad ON auditoria_acceso (entidad, entidad_id, created_at)")

    for tabla in ("muestra", "lote"):  # constantes: no hay datos del usuario en el SQL
        op.execute(
            f"INSERT INTO {tabla}_estado_historial ({tabla}_id, estado_anterior, estado_nuevo, motivo) "  # noqa: S608
            f"SELECT id, NULL, estado, '{MOTIVO_MIGRACION}' FROM {tabla}"
        )
    op.execute(
        "INSERT INTO auditoria_acceso (usuario_id, accion, entidad, entidad_id, created_at) "
        "SELECT medico_alta_id, 'ALTA_PACIENTE', 'paciente', id, created_at FROM paciente"
    )


def downgrade() -> None:
    # Las acciones nuevas no existían antes de 0007; VINCULAR_FAMILIA ya existía y se conserva sin detalle
    op.execute(
        "DELETE FROM auditoria_acceso "
        "WHERE accion IN ('ALTA_PACIENTE', 'EDITAR_PACIENTE', 'CARGAR_FAMILIOGRAMA')"
    )
    op.execute("DROP INDEX ix_auditoria_entidad")
    op.execute("ALTER TABLE auditoria_acceso DROP COLUMN detalle")
    op.execute("DROP TABLE lote_estado_historial")
    op.execute("DROP TABLE muestra_estado_historial")
