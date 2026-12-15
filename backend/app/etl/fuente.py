"""Extracción desde `lisogen` en una transacción de sólo lectura (Postgres no hace joins entre bases).

No se lee nombre, DNI ni contacto del Paciente: el DW sólo guarda códigos seudónimos."""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.config import get_settings

Fila = dict[str, Any]

_engine: AsyncEngine | None = None


def get_fuente_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_async_engine(get_settings().bi_fuente_url, pool_pre_ping=True)
    return _engine


@dataclass
class Fuente:
    pacientes: list[Fila]
    medicos: list[Fila]
    patologias: list[Fila]
    obras_sociales: list[Fila]
    centros: list[Fila]
    estudios: list[Fila]
    diagnosticos: list[Fila]
    historial: list[Fila]
    autorizaciones: list[Fila]
    reautorizaciones: list[Fila]
    pagos: list[Fila]
    movimientos: list[Fila]
    cupones_usados: list[Fila]
    estudios_con_vus: list[Fila]
    estudios_con_reextraccion: list[Fila]


CONSULTAS: dict[str, str] = {
    "pacientes": """
        SELECT p.id, p.fecha_nacimiento, p.familia_codigo, p.familiograma_archivo_id,
               (SELECT count(*) FROM familiar f WHERE f.paciente_id = p.id) AS cant_familiares,
               (SELECT min(e.created_at) FROM estudio e WHERE e.paciente_id = p.id) AS primer_alta
        FROM paciente p ORDER BY p.id
    """,
    "medicos": """
        SELECT pm.usuario_id AS id, u.nombre, u.apellido, pm.matricula,
               (SELECT es.nombre FROM profesional_especialidad pe
                  JOIN especialidad es ON es.id = pe.especialidad_id
                 WHERE pe.usuario_id = pm.usuario_id
                 ORDER BY pe.especialidad_id LIMIT 1) AS especialidad
        FROM profesional_medico pm JOIN usuario u ON u.id = pm.usuario_id
        ORDER BY pm.usuario_id
    """,
    "patologias": """
        SELECT p.id, p.nombre,
               (SELECT g.simbolo FROM patologia_gen pg JOIN gen g ON g.id = pg.gen_id
                 WHERE pg.patologia_id = p.id ORDER BY pg.gen_id LIMIT 1) AS gen_principal
        FROM patologia p ORDER BY p.id
    """,
    "obras_sociales": "SELECT id, nombre, codigo_externo FROM obra_social ORDER BY id",
    "centros": """
        SELECT c.id, c.nombre, pr.nombre AS provincia, c.latitud, c.longitud
        FROM centro_extraccion c JOIN provincia pr ON pr.id = c.provincia_id
        ORDER BY c.id
    """,
    # presupuesto.estudio_id es UNIQUE: a lo sumo un presupuesto por Estudio.
    "estudios": """
        SELECT e.id, e.codigo, e.tipo::text AS tipo, e.urgente, e.paciente_id, e.medico_tratante_id,
               e.created_at, e.finalizado_at, e.estado::text AS estado, e.inasistencias,
               (SELECT min(ep.patologia_id) FROM estudio_patologia ep WHERE ep.estudio_id = e.id)
                   AS patologia_id,
               pr.id AS presupuesto_id, pr.modalidad::text AS modalidad, pr.obra_social_id,
               pr.monto_base_usd, pr.descuento_cupon_usd, pr.monto_a_pagar_usd, pr.emitido_at,
               pr.cupon_id,
               t.centro_id, t.inicio AS turno_inicio,
               r.tipo::text AS resultado
        FROM estudio e
        LEFT JOIN presupuesto pr ON pr.estudio_id = e.id
        LEFT JOIN resultado r ON r.estudio_id = e.id
        LEFT JOIN LATERAL (
            SELECT t.centro_id, t.inicio FROM turno t
             WHERE t.estudio_id = e.id AND t.cancelado_at IS NULL AND t.estado <> 'AUSENTE'
             ORDER BY t.created_at DESC, t.id DESC LIMIT 1
        ) t ON true
        ORDER BY e.id
    """,
    "diagnosticos": """
        SELECT paciente_id, patologia_id, tipo_sospecha::text AS tipo_sospecha
        FROM diagnostico_presuntivo ORDER BY created_at, id
    """,
    "historial": """
        SELECT estudio_id, id, estado_nuevo::text AS estado_nuevo, created_at
        FROM estudio_estado_historial ORDER BY estudio_id, created_at, id
    """,
    "autorizaciones": """
        SELECT estudio_id, resultado::text AS resultado, created_at
        FROM autorizacion_obra_social ORDER BY estudio_id, created_at, id
    """,
    "reautorizaciones": """
        SELECT estudio_id, estado::text AS estado, created_at, resuelto_at
        FROM solicitud_reautorizacion ORDER BY estudio_id, created_at, id
    """,
    # Pagos con su Estudio (vía presupuesto) y, si lo hay, el intento de Mercado Pago que lo acreditó.
    "pagos": """
        SELECT pg.id, pr.estudio_id, pg.monto_usd, pg.referencia_sim, pg.created_at, pg.anulado_at,
               im.orden_id AS mp_orden_id, im.referencia AS mp_referencia
        FROM pago pg
        JOIN presupuesto pr ON pr.id = pg.presupuesto_id
        LEFT JOIN intento_mercadopago im ON im.pago_id = pg.id
        ORDER BY pr.estudio_id, pg.created_at, pg.id
    """,
    "movimientos": """
        SELECT id, estudio_id, concepto::text AS concepto, monto_usd, pago_id, created_at
        FROM movimiento_financiero ORDER BY created_at, id
    """,
    "cupones_usados": """
        SELECT pr.estudio_id, c.id AS cupon_id, c.generado_por, c.usado_at
        FROM presupuesto pr JOIN cupon c ON c.id = pr.cupon_id
    """,
    "estudios_con_vus": """
        SELECT DISTINCT r.estudio_id FROM resultado r
        JOIN resultado_variante rv ON rv.resultado_id = r.id
        WHERE rv.clasificacion = 'SIGNIFICADO_INCIERTO'
    """,
    "estudios_con_reextraccion": "SELECT DISTINCT estudio_id FROM solicitud_reextraccion",
}


async def _filas(conn: AsyncConnection, sql: str) -> list[Fila]:
    return [dict(r) for r in (await conn.execute(text(sql))).mappings()]


async def leer() -> Fuente:
    async with get_fuente_engine().connect() as conn:
        await conn.execute(text("SET TRANSACTION READ ONLY"))
        datos = {nombre: await _filas(conn, sql) for nombre, sql in CONSULTAS.items()}
        await conn.rollback()
    return Fuente(**datos)
