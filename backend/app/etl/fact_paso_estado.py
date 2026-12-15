"""FactPasoEstado: un paso por cada fila de estudio_estado_historial, salvo la terminal.

Terminal es la última fila cuando es FINALIZADO, o RECHAZADO sin una solicitud de reautorización PENDIENTE
(RECHAZADO terminal): el Estudio está cerrado y su último estado no abre un paso."""

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from itertools import groupby
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.domain.enums import EstadoEstudio, EstadoReaut
from app.domain.reglas import TZ_AR
from app.etl.estaticas import ESTADO_KEY
from app.etl.estudio_base import ClavesEstudio
from app.etl.fuente import Fuente

SEGUNDOS_DIA = Decimal(86400)
CENTESIMO = Decimal("0.01")

INSERT = text(
    """
    INSERT INTO fact_paso_estado (
      codigo_estudio, nro_paso, estado_key, estado_siguiente_key, fecha_entrada_key, fecha_salida_key,
      paciente_key, medico_key, patologia_key, obra_social_key, centro_key, perfil_key,
      dias_en_estado, en_curso, estancado, es_reingreso
    ) VALUES (
      :codigo_estudio, :nro_paso, :estado_key, :estado_siguiente_key, :fecha_entrada_key, :fecha_salida_key,
      :paciente_key, :medico_key, :patologia_key, :obra_social_key, :centro_key, :perfil_key,
      :dias_en_estado, :en_curso, 0, :es_reingreso
    )
    """
)

# Un estado con menos de 5 pasos cerrados no tiene historia suficiente y nunca marca estancado.
ESTANCADO = text(
    """
    WITH p90 AS (
      SELECT estado_key,
             percentile_cont(0.9) WITHIN GROUP (ORDER BY dias_en_estado) AS p90,
             count(*) AS n
      FROM fact_paso_estado
      WHERE en_curso = 0
      GROUP BY estado_key
    )
    UPDATE fact_paso_estado f
    SET estancado = 1
    FROM p90
    WHERE f.estado_key = p90.estado_key
      AND f.en_curso = 1
      AND p90.n >= 5
      AND f.dias_en_estado > p90.p90
    """
)


@dataclass(frozen=True)
class Esperado:
    """Lo que las validaciones esperan de cada Estudio, calculado desde la fuente."""

    filas_historial: int
    pasos: int
    dias_total: Decimal  # fin (entrada terminal o corte) − primera entrada, sin redondear por paso


def fecha_key(dt: datetime) -> int:
    return int(dt.astimezone(TZ_AR).strftime("%Y%m%d"))


def dias(desde: datetime, hasta: datetime) -> Decimal:
    return Decimal(str((hasta - desde).total_seconds())) / SEGUNDOS_DIA


def fines_terminales(fuente: Fuente) -> dict[int, datetime]:
    """{estudio_id: entrada al estado terminal} de los Estudios cerrados (FINALIZADO o RECHAZADO terminal)."""
    pendientes = {r["estudio_id"] for r in fuente.reautorizaciones if r["estado"] == EstadoReaut.PENDIENTE}
    fines: dict[int, datetime] = {}
    for estudio_id, grupo in groupby(fuente.historial, key=lambda h: h["estudio_id"]):
        ultimo = list(grupo)[-1]
        estado = ultimo["estado_nuevo"]
        if estado == EstadoEstudio.FINALIZADO or (
            estado == EstadoEstudio.RECHAZADO and estudio_id not in pendientes
        ):
            fines[estudio_id] = ultimo["created_at"]
    return fines


def armar_pasos(
    fuente: Fuente, claves: dict[int, ClavesEstudio], corte: datetime
) -> tuple[list[dict[str, Any]], dict[str, Esperado]]:
    filas: list[dict[str, Any]] = []
    esperado: dict[str, Esperado] = {}
    fines = fines_terminales(fuente)
    for estudio_id, grupo in groupby(fuente.historial, key=lambda h: h["estudio_id"]):
        historial = list(grupo)  # ya viene ordenado por (created_at, id)
        c = claves[estudio_id]
        terminal = estudio_id in fines
        n_pasos = len(historial) - (1 if terminal else 0)
        vistos: set[str] = set()
        for i in range(n_pasos):
            actual = historial[i]
            entrada = actual["created_at"]
            siguiente = historial[i + 1] if i + 1 < len(historial) else None
            salida = siguiente["created_at"] if siguiente else corte
            filas.append(
                {
                    "codigo_estudio": c.codigo,
                    "nro_paso": i + 1,
                    "estado_key": ESTADO_KEY.get(actual["estado_nuevo"], 0),
                    "estado_siguiente_key": ESTADO_KEY.get(siguiente["estado_nuevo"], 0) if siguiente else 0,
                    "fecha_entrada_key": fecha_key(entrada),
                    "fecha_salida_key": fecha_key(salida) if siguiente else 0,
                    "paciente_key": c.paciente_key,
                    "medico_key": c.medico_key,
                    "patologia_key": c.patologia_key,
                    "obra_social_key": c.obra_social_key,
                    "centro_key": c.centro_key,
                    "perfil_key": c.perfil_key,
                    "dias_en_estado": dias(entrada, salida).quantize(CENTESIMO, ROUND_HALF_UP),
                    "en_curso": 0 if siguiente else 1,
                    "es_reingreso": 1 if actual["estado_nuevo"] in vistos else 0,
                }
            )
            vistos.add(actual["estado_nuevo"])
        fin = fines.get(estudio_id, corte)
        esperado[c.codigo] = Esperado(
            filas_historial=len(historial),
            pasos=n_pasos,
            dias_total=dias(historial[0]["created_at"], fin),
        )
    return filas, esperado


async def cargar(
    conn: AsyncConnection, fuente: Fuente, claves: dict[int, ClavesEstudio], corte: datetime
) -> tuple[list[dict[str, Any]], dict[str, Esperado]]:
    """Devuelve los pasos (para que fact_estudio sume sus días sin recalcular) y lo esperado por Estudio."""
    filas, esperado = armar_pasos(fuente, claves, corte)
    if filas:
        await conn.execute(INSERT, filas)
    await conn.execute(ESTANCADO)
    return filas, esperado
