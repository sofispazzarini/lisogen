"""Validaciones de fact_paso_estado. Corren dentro de la transacción del ETL: si una falla, rollback."""

from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.etl.fact_paso_estado import Esperado

TOLERANCIA_MIN = Decimal("0.01")
# Cada paso se redondea a 2 decimales (error ≤ 0,005); con muchos pasos la suma puede correrse más de 0,01.
TOLERANCIA_POR_PASO = Decimal("0.005")


# Las 11 validaciones; cada corrida las guarda (con su resultado) en etl_corrida.validaciones.
VALIDACIONES: dict[int, str] = {
    1: "Todos los estados del historial están en dim_estado",
    2: "Ningún paso tiene días negativos",
    3: "La suma de días de cada Estudio cierra con su duración",
    4: "Un paso por fila de historial (menos la terminal)",
    5: "A lo sumo un paso abierto por Estudio",
    6: "fact_paso_estado sin claves foráneas nulas",
    7: "Una fila de fact_estudio por Estudio de la fuente",
    8: "Días internos + externos = días totales",
    9: "Cobrado + Obra Social + Cupón = monto total",
    10: "Deuda no negativa y tramo coherente",
    11: "fact_estudio y fact_movimiento sin claves foráneas nulas",
}


class ValidacionError(Exception):
    def __init__(self, errores: list[str]) -> None:
        super().__init__("\n".join(errores))
        self.errores = errores


async def _filas(conn: AsyncConnection, sql: str) -> list[tuple]:
    return [tuple(r) for r in (await conn.execute(text(sql))).all()]


def _tolerancia(pasos: int) -> Decimal:
    return max(TOLERANCIA_MIN, TOLERANCIA_POR_PASO * pasos)


def _primeros(filas: list, n: int = 10) -> str:
    resto = f" … y {len(filas) - n} más" if len(filas) > n else ""
    return f"{filas[:n]}{resto}"


async def validar(
    conn: AsyncConnection, esperado: dict[str, Esperado], estudios_fuente: int
) -> list[dict[str, object]]:
    """Corre las 11 validaciones. Si alguna falla lanza ValidacionError (rollback del ETL);
    si pasan todas, devuelve [{nro, descripcion, ok}] para etl_corrida."""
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
        # 3. La suma de días cierra con (fin − primera entrada); fin = entrada terminal o corte.
        tolerancia = _tolerancia(esp.pasos)
        if abs(suma - esp.dias_total) > tolerancia:
            errores.append(
                f"[3] {codigo}: suma de días {suma} ≠ {esp.dias_total:.4f} (fin − primera entrada, "
                f"tolerancia {tolerancia})"
            )
        # 4. Un paso por fila de historial, menos la terminal (FINALIZADO o RECHAZADO terminal).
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

    errores += await _validar_hechos(conn, esperado, estudios_fuente)
    if errores:
        raise ValidacionError(errores)
    return [{"nro": nro, "descripcion": desc, "ok": True} for nro, desc in VALIDACIONES.items()]


async def _validar_hechos(
    conn: AsyncConnection, esperado: dict[str, Esperado], estudios_fuente: int
) -> list[str]:
    errores: list[str] = []

    # 7. Una fila de fact_estudio por Estudio de la fuente.
    n = await conn.scalar(text("SELECT count(*) FROM fact_estudio"))
    if n != estudios_fuente:
        errores.append(f"[7] fact_estudio tiene {n} filas y la fuente {estudios_fuente} Estudios")

    # 8. Días internos + externos = días totales (misma tolerancia que la 3).
    descuadres = []
    for codigo, internos, externos, total in await _filas(
        conn, "SELECT codigo_estudio, dias_internos, dias_externos, dias_total FROM fact_estudio ORDER BY 1"
    ):
        pasos = esperado[codigo].pasos if codigo in esperado else 0
        if abs(internos + externos - total) > _tolerancia(pasos):
            descuadres.append((codigo, internos, externos, total))
    if descuadres:
        errores.append(f"[8] dias_internos + dias_externos ≠ dias_total: {_primeros(descuadres)}")

    # 9. Con pago vigente, lo cobrado + la Obra Social + el Cupón cierran con el monto total.
    no_cierran = await _filas(
        conn,
        "SELECT codigo_estudio, monto_total, monto_cobrado, monto_cobertura_os, monto_descuento_cupon "
        "FROM fact_estudio WHERE fecha_pago IS NOT NULL "
        "AND abs(monto_cobrado + monto_cobertura_os + monto_descuento_cupon - monto_total) > 0.01 ORDER BY 1",
    )
    if no_cierran:
        errores.append(f"[9] montos que no cierran (total, cobrado, OS, cupón): {_primeros(no_cierran)}")

    # 10. Deuda no negativa y tramo 0 sólo sin deuda.
    deuda_mal = await _filas(
        conn,
        "SELECT codigo_estudio, deuda_actual, tramo_deuda_key FROM fact_estudio "
        "WHERE deuda_actual < 0 OR ((tramo_deuda_key = 0) <> (deuda_actual = 0)) ORDER BY 1",
    )
    if deuda_mal:
        errores.append(f"[10] deuda negativa o tramo incoherente: {_primeros(deuda_mal)}")

    # 11. Sin claves foráneas nulas en los dos hechos.
    nulas_fe = await conn.scalar(
        text(
            "SELECT count(*) FROM fact_estudio WHERE fecha_alta_key IS NULL OR fecha_fin_key IS NULL "
            "OR paciente_key IS NULL OR medico_key IS NULL OR patologia_key IS NULL "
            "OR obra_social_key IS NULL OR centro_key IS NULL OR perfil_key IS NULL "
            "OR estado_actual_key IS NULL OR tramo_deuda_key IS NULL"
        )
    )
    nulas_fm = await conn.scalar(
        text(
            "SELECT count(*) FROM fact_movimiento_financiero WHERE fecha_key IS NULL "
            "OR tipo_mov_key IS NULL OR paciente_key IS NULL OR medico_key IS NULL "
            "OR patologia_key IS NULL OR obra_social_key IS NULL"
        )
    )
    if nulas_fe or nulas_fm:
        errores.append(f"[11] claves foráneas nulas: fact_estudio {nulas_fe}, fact_movimiento {nulas_fm}")
    return errores
