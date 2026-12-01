"""Acceso a la historia clínica: el Paciente le da permiso de lectura a otro Médico (DECISIONES D5).

- `acceso_historia`: un Paciente otorga a un Médico la lectura de su resumen de historia clínica y de sus
  síntomas. El permiso dura hasta que el Paciente lo revoca (`revocado_at`); queda el historial de los
  otorgados. Sólo puede haber un permiso vigente por par Paciente-Médico.

Revision ID: 0007_acceso_historia
Revises: 0006_familia_y_mala_calidad
Create Date: 2026-11-28
"""

from alembic import op

revision = "0007_acceso_historia"
down_revision = "0006_familia_y_mala_calidad"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE acceso_historia (
          id           bigserial PRIMARY KEY,
          paciente_id  bigint NOT NULL REFERENCES paciente(id) ON DELETE CASCADE,
          medico_id    bigint NOT NULL REFERENCES profesional_medico(usuario_id) ON DELETE CASCADE,
          otorgado_at  timestamptz NOT NULL DEFAULT now(),
          revocado_at  timestamptz
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_acceso_historia_vigente ON acceso_historia (paciente_id, medico_id) "
        "WHERE revocado_at IS NULL"
    )
    op.execute(
        "CREATE INDEX ix_acceso_historia_medico ON acceso_historia (medico_id) WHERE revocado_at IS NULL"
    )


def downgrade() -> None:
    op.execute("DROP TABLE acceso_historia")
