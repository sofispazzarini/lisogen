"""Validaciones de fact_paso_estado. Corren dentro de la transacción del ETL: si una falla, rollback."""

from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.etl.fact_paso_estado import Esperado

TOLERANCIA_MIN = Decimal("0.01")
# Cada paso se redondea a 2 decimales (error ≤ 0,005); con muchos pasos la suma puede correrse más de 0,01.
TOLERANCIA_POR_PASO = Decimal("0.005")


class ValidacionError(Exception):
    def __init__(self, errores: list[str]) -> None:
        super().__init__("\n".join(errores))
        self.errores = errores


async def _filas(conn: AsyncConnection, sql: str) -> list[tuple]:
    return [tuple(r) for r in (await conn.execute(text(sql))).all()]


async def validar(conn: AsyncConnection, esperado: dict[str, Esperado]) -> None:
    errores: list[str] = []

    # 1. Todos los estados del historial tienen fila en dim_estado.
    sin_estado = await _filas(
        conn, "SELECT codigo_estudio, nro_paso FROM fact_paso_estado WHERE estado_key = 0 ORDER BY 1, 2"
    )
    if sin_estado:
        errores.append(f"[1] pasos con estado_key = 0 (estado fuera de dim_estado): {sin_estado}")

    # 2. Sin días negativos.
    negativos = await _filas(
        conn,
        "SELECT codigo_estudio, nro_paso, dias_en_estado FROM fact_paso_estado "
        "WHERE dias_en_estado < 0 ORDER BY 1, 2",
    )
    if negativos:
        errores.append(f"[2] pasos con dias_en_estado < 0 (¿corte anterior a los datos?): {negativos}")

    por_estudio = {
        codigo: (int(pasos), Decimal(suma), int(abiertos))
        for codigo, pasos, suma, abiertos in await _filas(
            conn,
            "SELECT codigo_estudio, count(*), sum(dias_en_estado), sum(en_curso) "
            "FROM fact_paso_estado GROUP BY codigo_estudio",
        )
    }

    for codigo, esp in sorted(esperado.items()):
        pasos, suma, abiertos = por_estudio.get(codigo, (0, Decimal(0), 0))
        # 3. La suma de días cierra con (fin − primera entrada).
        tolerancia = max(TOLERANCIA_MIN, TOLERANCIA_POR_PASO * esp.pasos)
        if abs(suma - esp.dias_total) > tolerancia:
            errores.append(
                f"[3] {codigo}: suma de días {suma} ≠ {esp.dias_total:.4f} (fin − primera entrada, "
                f"tolerancia {tolerancia})"
            )
        # 4. Un paso por fila de historial, menos el FINALIZADO terminal.
        if pasos != esp.pasos:
            errores.append(
                f"[4] {codigo}: {pasos} pasos, se esperaban {esp.pasos} "
                f"({esp.filas_historial} filas de historial)"
            )
        # 5. A lo sumo un paso abierto.
        if abiertos > 1:
            errores.append(f"[5] {codigo}: {abiertos} pasos con en_curso = 1")

    sobrantes = sorted(por_estudio.keys() - esperado.keys())
    if sobrantes:
        errores.append(f"[4] estudios en la tabla sin historial en la fuente: {sobrantes}")

    # 6. Ninguna clave foránea nula.
    nulas = await _filas(
        conn,
        "SELECT count(*) FROM fact_paso_estado WHERE estado_key IS NULL OR estado_siguiente_key IS NULL "
        "OR fecha_entrada_key IS NULL OR fecha_salida_key IS NULL OR paciente_key IS NULL "
        "OR medico_key IS NULL OR patologia_key IS NULL OR obra_social_key IS NULL "
        "OR centro_key IS NULL OR perfil_key IS NULL",
    )
    if nulas[0][0]:
        errores.append(f"[6] {nulas[0][0]} pasos con alguna clave foránea nula")

    if errores:
        raise ValidacionError(errores)
