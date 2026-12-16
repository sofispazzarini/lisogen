"""SQL del tablero de BI. Sólo agrega (SUM, COUNT, cocientes, percentile_cont): lo que es por fila lo calcula
el ETL.

Seguridad: el texto SQL se arma únicamente con fragmentos constantes de este módulo (los niveles se eligen en
diccionarios fijos a partir de un Literal ya validado); todo valor que viene del request va como parámetro
enlazado. Por eso los `noqa: S608`."""

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.bi.schemas import Kpi, Meta

TIPO_CUPON = 4  # dim_tipo_movimiento (app/etl/estaticas.py)
TIPO_PERDIDA = 5
OS_PARTICULAR = 1  # dim_obra_social: 0 = Sin dato, 1 = Particular

NivelCuellos = Literal["etapa", "estado"]
NivelPlata = Literal["anio", "trimestre", "mes"]
NivelLogistica = Literal["provincia", "centro"]
NivelPatologia = Literal["grupo", "patologia"]
NivelMedico = Literal["especialidad", "medico"]

# Clave de fecha (AAAAMMDD) que filtra cada hecho por año y mes (alias fijos de las consultas de abajo).
FECHA_ALTA = "f.fecha_alta_key"
FECHA_FIN = "f.fecha_fin_key"
FECHA_PASO = "p.fecha_entrada_key"
FECHA_MOV = "m.fecha_key"
MESES_CORTOS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")

PERIODO: dict[NivelPlata, str] = {
    "anio": "d.anio::text",
    "trimestre": "d.anio || '-T' || d.trimestre",
    "mes": "to_char(d.fecha, 'YYYY-MM')",
}
NIVEL_CENTRO: dict[NivelLogistica, tuple[str, str]] = {  # (clave, etiqueta)
    "provincia": ("c.provincia", "c.provincia"),
    "centro": ("c.centro_key::text", "c.centro"),
}
NIVEL_PATOLOGIA: dict[NivelPatologia, str] = {"grupo": "pa.grupo", "patologia": "pa.patologia"}
NIVEL_MEDICO: dict[NivelMedico, str] = {"especialidad": "md.especialidad", "medico": "md.medico"}


@dataclass(frozen=True)
class Filtros:
    """Cada filtro acepta varios valores (OR dentro del filtro, AND entre filtros). Vacío = sin filtrar."""

    anios: tuple[int, ...] = ()
    meses: tuple[int, ...] = ()  # mes del año (1 a 12), combinable con los años
    grupos: tuple[str, ...] = ()
    patologia_keys: tuple[int, ...] = ()
    obra_social_keys: tuple[int, ...] = ()

    def donde(self, alias: str, fecha: str | None) -> tuple[str, dict[str, Any]]:
        """Condiciones del WHERE para el hecho `alias`; `fecha` es su clave AAAAMMDD (None = "hoy")."""
        condiciones = ["TRUE"]
        params: dict[str, Any] = {}
        if self.patologia_keys:
            condiciones.append(f"{alias}.patologia_key = ANY(:patologia_keys)")
            params["patologia_keys"] = list(self.patologia_keys)
        if self.grupos:
            condiciones.append(
                f"{alias}.patologia_key IN "  # noqa: S608
                "(SELECT patologia_key FROM dim_patologia WHERE grupo = ANY(:grupos))"
            )
            params["grupos"] = list(self.grupos)
        if self.obra_social_keys:
            condiciones.append(f"{alias}.obra_social_key = ANY(:obra_social_keys)")
            params["obra_social_keys"] = list(self.obra_social_keys)
        if fecha is not None and self.anios:
            condiciones.append(f"{fecha} / 10000 = ANY(:anios)")
            params["anios"] = list(self.anios)
        if fecha is not None and self.meses:
            condiciones.append(f"({fecha} / 100) % 100 = ANY(:meses)")
            params["meses"] = list(self.meses)
        return " AND ".join(condiciones), params


def _valor(v: Any) -> Any:
    return float(v) if isinstance(v, Decimal) else v


async def _filas(conn: AsyncConnection, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    resultado = await conn.execute(text(sql), params)
    return [{k: _valor(v) for k, v in fila.items()} for fila in resultado.mappings()]


async def _fila(conn: AsyncConnection, sql: str, params: dict[str, Any]) -> dict[str, Any]:
    filas = await _filas(conn, sql, params)
    return filas[0] if filas else {}


async def corte(conn: AsyncConnection) -> date | None:
    """Fecha de corte (hora argentina) de la última corrida del ETL."""
    valor: date | None = await conn.scalar(
        text(
            "SELECT (corte AT TIME ZONE 'America/Argentina/Buenos_Aires')::date "
            "FROM etl_corrida ORDER BY ejecutado DESC LIMIT 1"
        )
    )
    return valor


def meta(fecha_corte: date | None, f: Filtros, nivel: Any = None, **extra: Any) -> Meta:
    # Con los nombres de los parámetros de la query (listas: cada filtro puede tener varios valores).
    filtros = {
        "anio": list(f.anios),
        "mes": list(f.meses),
        "grupo": list(f.grupos),
        "patologia_key": list(f.patologia_keys),
        "obra_social_key": list(f.obra_social_keys),
    }
    return Meta(corte=fecha_corte, filtros={**filtros, **extra}, nivel=nivel)


def _coma(x: Any, decimales: int = 1) -> str:
    """Número para los textos de contexto, con coma decimal (es-AR). Los `valor` siguen siendo números."""
    return f"{float(x):.{decimales}f}".replace(".", ",")


def _marcar_parcial(
    filas: list[dict[str, Any]], clave: str, fecha_corte: date | None
) -> list[dict[str, Any]]:
    """`parcial` = la fila es el mes del corte y el corte no es su último día (el mes no está completo)."""
    mes_corte = None
    if fecha_corte is not None:
        ultimo = calendar.monthrange(fecha_corte.year, fecha_corte.month)[1]
        if fecha_corte.day != ultimo:
            mes_corte = f"{fecha_corte:%Y-%m}"
    for fila in filas:
        fila["parcial"] = fila[clave] == mes_corte
    return filas


def _contexto_anio(f: Filtros, base: str) -> str:
    partes = [base]
    if f.anios:
        partes.append(", ".join(str(a) for a in sorted(f.anios)))
    if f.meses:
        partes.append(", ".join(MESES_CORTOS[m - 1] for m in sorted(f.meses)))
    return " · ".join(partes)


def _kpi_pct(id: str, titulo: str, parte: Any, total: Any, de_que: str) -> Kpi:
    """KPI de conteo mostrado como porcentaje: valor = parte / total, contexto = "N de M <de_que>"."""
    parte, total = int(parte or 0), int(total or 0)
    valor = round(100.0 * parte / total, 1) if total else None
    return Kpi(
        id=id,
        titulo=titulo,
        valor=valor,
        unidad="%",
        contexto=f"{f'{parte:,}'.replace(',', '.')} de {f'{total:,}'.replace(',', '.')} {de_que}",
    )


# ---------------------------------------------------------------------------------------------------------
# /filtros
# ---------------------------------------------------------------------------------------------------------


async def filtros(conn: AsyncConnection) -> dict[str, Any]:
    anios = await _filas(
        conn,
        "SELECT fecha_alta_key / 10000 AS anio FROM fact_estudio WHERE fecha_alta_key > 0 "
        "UNION SELECT fecha_key / 10000 FROM fact_movimiento_financiero WHERE fecha_key > 0 ORDER BY 1",
        {},
    )
    grupos = await _filas(
        conn, "SELECT DISTINCT grupo FROM dim_patologia WHERE patologia_key <> 0 ORDER BY grupo", {}
    )
    return {
        "anios": [a["anio"] for a in anios],
        "meses": [{"key": i + 1, "etiqueta": m} for i, m in enumerate(MESES_CORTOS)],
        "grupos": [g["grupo"] for g in grupos],
        "patologias": await _filas(
            conn,
            "SELECT patologia_key AS key, patologia AS etiqueta, grupo FROM dim_patologia "
            "WHERE patologia_key <> 0 ORDER BY patologia",
            {},
        ),
        "obras_sociales": await _filas(
            conn,
            "SELECT obra_social_key AS key, nombre_corto AS etiqueta, obra_social AS obra_social_completo, "
            "tipo_cobertura AS tipo "
            "FROM dim_obra_social WHERE obra_social_key <> 0 ORDER BY obra_social_key",
            {},
        ),
    }


# ---------------------------------------------------------------------------------------------------------
# /pulso
# ---------------------------------------------------------------------------------------------------------


async def pulso(conn: AsyncConnection, f: Filtros, fecha_corte: date | None) -> tuple[list[Kpi], dict]:
    hoy, p_hoy = f.donde("f", None)
    fin, p_fin = f.donde("f", FECHA_FIN)
    alta, p_alta = f.donde("f", FECHA_ALTA)
    mov, p_mov = f.donde("m", FECHA_MOV)
    mes_corte = fecha_corte.year * 100 + fecha_corte.month if fecha_corte else 0

    hoy_tot = await _fila(
        conn,
        f"SELECT coalesce(sum(f.en_curso), 0) AS en_curso, count(*) AS total FROM fact_estudio f WHERE {hoy}",  # noqa: S608
        p_hoy,
    )
    en_curso = hoy_tot.get("en_curso")
    fin_mes = await conn.scalar(
        text(
            f"SELECT count(*) FROM fact_estudio f WHERE f.finalizado = 1 "  # noqa: S608
            f"AND f.fecha_fin_key / 100 = :mes_corte AND {fin}"
        ),
        {**p_fin, "mes_corte": mes_corte},
    )
    totales = await _fila(
        conn,
        "SELECT round(CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY f.dias_total) AS numeric), 1) "  # noqa: S608
        "AS mediana, round(100.0 * sum(f.dias_externos) / nullif(sum(f.dias_total), 0), 1) AS pct_externo "
        f"FROM fact_estudio f WHERE f.finalizado = 1 AND {fin}",
        p_fin,
    )
    kpis = [
        _kpi_pct("en_curso", "Estudios en curso", en_curso, hoy_tot.get("total"), "estudios, hoy"),
        _kpi_pct(
            "finalizados_mes",
            "Finalizados en el mes",
            fin_mes,
            int(en_curso or 0) + int(fin_mes or 0),
            f"activos en {fecha_corte:%m/%Y}" if fecha_corte else "activos en el mes",
        ),
        Kpi(
            id="mediana_total",
            titulo="Mediana de días por Estudio",
            valor=totales.get("mediana"),
            unidad="días",
            contexto=_contexto_anio(f, "finalizados"),
        ),
        Kpi(
            id="pct_externo",
            titulo="Tiempo en manos externas",
            valor=totales.get("pct_externo"),
            unidad="%",
            contexto=_contexto_anio(f, "finalizados"),
        ),
    ]
    series = {
        "ingresos_finalizados": _marcar_parcial(
            await _filas(
                conn,
                f"""
            WITH i AS (SELECT f.fecha_alta_key / 100 AS am, count(*) AS n FROM fact_estudio f
                       WHERE {alta} GROUP BY 1),
                 t AS (SELECT f.fecha_fin_key / 100 AS am, count(*) AS n FROM fact_estudio f
                       WHERE f.finalizado = 1 AND {fin} GROUP BY 1)
            SELECT to_char(to_date(am::text, 'YYYYMM'), 'YYYY-MM') AS mes,
                   coalesce(i.n, 0) AS ingresados, coalesce(t.n, 0) AS finalizados
            FROM i FULL JOIN t USING (am) ORDER BY am
            """,  # noqa: S608
                {**p_alta, **p_fin},
            ),
            "mes",
            fecha_corte,
        ),
        "interno_externo": await _filas(
            conn,
            f"""
            SELECT d.anio || '-T' || d.trimestre AS trimestre,
                   round(sum(f.dias_internos), 1) AS dias_internos,
                   round(sum(f.dias_externos), 1) AS dias_externos
            FROM fact_estudio f JOIN dim_fecha d ON d.fecha_key = f.fecha_fin_key
            WHERE f.finalizado = 1 AND {fin} GROUP BY 1 ORDER BY 1
            """,  # noqa: S608
            p_fin,
        ),
        "caja_mensual": _marcar_parcial(
            await _filas(
                conn,
                f"""
            SELECT to_char(d.fecha, 'YYYY-MM') AS mes, round(sum(m.monto_usd), 2) AS caja
            FROM fact_movimiento_financiero m
            JOIN dim_tipo_movimiento t USING (tipo_mov_key)
            JOIN dim_fecha d ON d.fecha_key = m.fecha_key
            WHERE t.naturaleza = 'Ingreso' AND {mov} GROUP BY 1 ORDER BY 1
            """,  # noqa: S608
                p_mov,
            ),
            "mes",
            fecha_corte,
        ),
    }
    return kpis, series


# ---------------------------------------------------------------------------------------------------------
# /cuellos
# ---------------------------------------------------------------------------------------------------------


def _percentil(q: str) -> str:
    return f"round(CAST(percentile_cont({q}) WITHIN GROUP (ORDER BY p.dias_en_estado) AS numeric), 1)"


# Sólo pasos cerrados: los abiertos todavía no tienen su duración final.
DIAS_POR_ESTADO: dict[NivelCuellos, str] = {
    "estado": """
        SELECT e.codigo AS clave, e.estado AS etiqueta, e.responsable, e.es_externo, e.orden, count(*) AS n,
               {mediana} AS mediana, {p90} AS p90
        FROM fact_paso_estado p JOIN dim_estado e USING (estado_key)
        WHERE p.en_curso = 0 AND p.estado_key <> 0 AND {donde}
        GROUP BY e.codigo, e.estado, e.responsable, e.es_externo, e.orden
        ORDER BY e.orden
    """,
    "etapa": """
        SELECT e.etapa AS clave, e.etapa AS etiqueta,
               mode() WITHIN GROUP (ORDER BY e.responsable) AS responsable,
               bool_and(e.es_externo) AS es_externo, min(e.orden) AS orden, count(*) AS n,
               {mediana} AS mediana, {p90} AS p90
        FROM fact_paso_estado p JOIN dim_estado e USING (estado_key)
        WHERE p.en_curso = 0 AND p.estado_key <> 0 AND {donde}
        GROUP BY e.etapa
        ORDER BY min(e.orden)
    """,
}


def _dias_por_estado(nivel: NivelCuellos, donde: str) -> str:
    return DIAS_POR_ESTADO[nivel].format(donde=donde, mediana=_percentil("0.5"), p90=_percentil("0.9"))


async def cuellos(
    conn: AsyncConnection, f: Filtros, fecha_corte: date | None, nivel: NivelCuellos, etapa: str | None
) -> tuple[list[Kpi], dict]:
    hoy, p_hoy = f.donde("p", None)
    paso, p_paso = f.donde("p", FECHA_PASO)
    sin_anio, p_sin_anio = f.donde("p", None)

    estancados = await conn.scalar(
        text(
            f"SELECT count(DISTINCT p.codigo_estudio) FROM fact_paso_estado p WHERE p.estancado = 1 AND {hoy}"  # noqa: S608
        ),
        p_hoy,
    )
    hoy_f, p_hoy_f = f.donde("f", None)
    en_curso = await conn.scalar(
        text(f"SELECT coalesce(sum(f.en_curso), 0) FROM fact_estudio f WHERE {hoy_f}"),  # noqa: S608
        p_hoy_f,
    )
    mas_lento = await _fila(
        conn,
        _dias_por_estado("estado", paso).replace("ORDER BY e.orden", "ORDER BY p90 DESC LIMIT 1"),
        p_paso,
    )
    por_pagar = await _fila(
        conn,
        "SELECT round(CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY p.dias_en_estado) AS numeric), 1) "  # noqa: S608
        "AS mediana FROM fact_paso_estado p JOIN dim_estado e USING (estado_key) "
        f"WHERE p.en_curso = 0 AND e.codigo = 'POR_PAGAR' AND {paso}",
        p_paso,
    )
    kpis = [
        _kpi_pct("estancados_hoy", "Estudios estancados", estancados, en_curso, "en curso, hoy"),
        Kpi(
            id="estado_mas_lento",
            titulo="Estado más lento",
            valor=mas_lento.get("etiqueta"),
            unidad="estado",
            contexto=f"p90: {_coma(mas_lento['p90'])} días" if mas_lento else None,
        ),
        Kpi(
            id="mediana_por_pagar",
            titulo="Mediana en Por pagar",
            valor=por_pagar.get("mediana"),
            unidad="días",
            contexto=_contexto_anio(f, "pasos cerrados"),
        ),
    ]

    donde_etapa, p_etapa = paso, dict(p_paso)
    if etapa is not None:
        donde_etapa += " AND e.etapa = :etapa"
        p_etapa["etapa"] = etapa
    meses_anio = (" AND d.anio = ANY(:anios)" if f.anios else "") + (
        " AND d.mes_numero = ANY(:meses)" if f.meses else ""
    )
    series = {
        "dias_por_estado": await _filas(conn, _dias_por_estado(nivel, donde_etapa), p_etapa),
        # Pasos abiertos al último día de cada mes (el mes del corte, al día del corte).
        "abiertos_por_mes": _marcar_parcial(
            await _filas(
                conn,
                f"""
            WITH meses AS (
              SELECT DISTINCT ON (d.anio, d.mes_numero)
                     d.fecha_key AS fin_key, to_char(d.fecha, 'YYYY-MM') AS mes
              FROM dim_fecha d
              WHERE d.fecha_key > 0 AND d.fecha_key <= :corte_key
                AND d.fecha_key >= (SELECT min(fecha_entrada_key) FROM fact_paso_estado){meses_anio}
              ORDER BY d.anio, d.mes_numero, d.fecha DESC
            )
            SELECT m.mes, e.etapa, count(*) AS cantidad
            FROM meses m
            JOIN fact_paso_estado p
              ON p.fecha_entrada_key <= m.fin_key AND (p.en_curso = 1 OR p.fecha_salida_key > m.fin_key)
            JOIN dim_estado e USING (estado_key)
            WHERE {sin_anio}
            GROUP BY m.mes, e.etapa
            ORDER BY m.mes, min(e.orden)
            """,  # noqa: S608
                {
                    **p_sin_anio,
                    **({"anios": list(f.anios)} if f.anios else {}),
                    **({"meses": list(f.meses)} if f.meses else {}),
                    "corte_key": int(f"{fecha_corte:%Y%m%d}") if fecha_corte else 0,
                },
            ),
            "mes",
            fecha_corte,
        ),
        "estancados": await _filas(
            conn,
            f"""
            SELECT p.codigo_estudio, e.estado, e.responsable, round(p.dias_en_estado, 1) AS dias,
                   o.nombre_corto AS obra_social, o.obra_social AS obra_social_completo, pa.patologia
            FROM fact_paso_estado p
            JOIN dim_estado e USING (estado_key)
            JOIN dim_obra_social o USING (obra_social_key)
            JOIN dim_patologia pa USING (patologia_key)
            WHERE p.estancado = 1 AND {hoy}
            ORDER BY p.dias_en_estado DESC, p.codigo_estudio
            """,  # noqa: S608
            p_hoy,
        ),
    }
    return kpis, series


# ---------------------------------------------------------------------------------------------------------
# /plata
# ---------------------------------------------------------------------------------------------------------


async def plata(
    conn: AsyncConnection,
    f: Filtros,
    nivel: NivelPlata,
    anio_padre: int | None,
    trimestre_padre: int | None,
    fecha_corte: date | None = None,
) -> tuple[list[Kpi], dict]:
    hoy, p_hoy = f.donde("f", None)
    alta, p_alta = f.donde("f", FECHA_ALTA)
    mov, p_mov = f.donde("m", FECHA_MOV)
    ingresos = (
        "FROM fact_movimiento_financiero m JOIN dim_tipo_movimiento t USING (tipo_mov_key) "
        "JOIN dim_fecha d ON d.fecha_key = m.fecha_key WHERE t.naturaleza = 'Ingreso' AND "
    )

    caja = await conn.scalar(text(f"SELECT coalesce(round(sum(m.monto_usd), 2), 0) {ingresos}{mov}"), p_mov)
    deuda = await _fila(
        conn,
        "SELECT coalesce(sum(f.deuda_actual), 0) AS total, "  # noqa: S608
        "coalesce(sum(f.deuda_actual) FILTER (WHERE f.dias_deuda > 90), 0) AS mas_90 "
        f"FROM fact_estudio f WHERE {hoy}",
        p_hoy,
    )
    rechazo = await conn.scalar(
        text(
            "SELECT round(100.0 * sum(f.rechazado) / nullif(count(*), 0), 1) FROM fact_estudio f "  # noqa: S608
            f"WHERE f.obra_social_key > {OS_PARTICULAR} AND {alta}"
        ),
        p_alta,
    )
    kpis = [
        Kpi(
            id="caja", titulo="Caja", valor=_valor(caja), unidad="USD", contexto=_contexto_anio(f, "ingresos")
        ),
        Kpi(
            id="deuda_total", titulo="Deuda de Pacientes", valor=deuda["total"], unidad="USD", contexto="hoy"
        ),
        Kpi(
            id="deuda_90",
            titulo="Deuda de más de 90 días",
            valor=deuda["mas_90"],
            unidad="USD",
            contexto="hoy",
        ),
        Kpi(
            id="tasa_rechazo",
            titulo="Rechazo de Obras Sociales",
            valor=_valor(rechazo),
            unidad="%",
            contexto=_contexto_anio(f, "estudios con obra social"),
        ),
    ]

    donde_caja, p_caja = mov, dict(p_mov)
    if anio_padre is not None:
        donde_caja += " AND d.anio = :anio_padre"
        p_caja["anio_padre"] = anio_padre
    if trimestre_padre is not None:
        donde_caja += " AND d.trimestre = :trimestre_padre"
        p_caja["trimestre_padre"] = trimestre_padre
    series = {
        "caja": _marcar_parcial(
            await _filas(
                conn,
                f"SELECT {PERIODO[nivel]} AS periodo, t.tipo, round(sum(m.monto_usd), 2) AS monto "
                f"{ingresos}{donde_caja} GROUP BY 1, t.tipo ORDER BY 1, t.tipo",
                p_caja,
            ),
            "periodo",
            # Sólo los meses pueden quedar parciales; año y trimestre se leen completos hasta el corte.
            fecha_corte if nivel == "mes" else None,
        ),
        "deuda_por_os": await _filas(
            conn,
            f"""
            SELECT o.nombre_corto AS obra_social, o.obra_social AS obra_social_completo, t.tramo,
                   t.orden AS orden_tramo, round(sum(f.deuda_actual), 2) AS monto
            FROM fact_estudio f
            JOIN dim_obra_social o USING (obra_social_key)
            JOIN dim_tramo_deuda t ON t.tramo_key = f.tramo_deuda_key
            WHERE f.deuda_actual > 0 AND {hoy}
            GROUP BY o.nombre_corto, o.obra_social, t.tramo, t.orden ORDER BY o.obra_social, t.orden
            """,  # noqa: S608
            p_hoy,
        ),
        "rechazo_por_os": await _filas(
            conn,
            f"""
            SELECT o.nombre_corto AS obra_social, o.obra_social AS obra_social_completo,
                   count(*) AS estudios, sum(f.rechazado) AS rechazados,
                   sum(f.reautorizado_judicial) AS reautorizados,
                   round(100.0 * sum(f.rechazado) / nullif(count(*), 0), 1) AS tasa
            FROM fact_estudio f JOIN dim_obra_social o USING (obra_social_key)
            WHERE f.obra_social_key > {OS_PARTICULAR} AND {alta}
            GROUP BY o.nombre_corto, o.obra_social ORDER BY tasa DESC NULLS LAST, o.obra_social
            """,  # noqa: S608
            p_alta,
        ),
        "cupones_por_medico": await _filas(
            conn,
            f"""
            SELECT md.medico, count(*) AS cantidad, round(sum(m.monto_usd), 2) AS monto
            FROM fact_movimiento_financiero m JOIN dim_medico md USING (medico_key)
            WHERE m.tipo_mov_key = {TIPO_CUPON} AND {mov}
            GROUP BY md.medico ORDER BY monto DESC, md.medico LIMIT 10
            """,  # noqa: S608
            p_mov,
        ),
    }
    return kpis, series


# ---------------------------------------------------------------------------------------------------------
# /logistica
# ---------------------------------------------------------------------------------------------------------


async def logistica(
    conn: AsyncConnection, f: Filtros, nivel: NivelLogistica, provincia: str | None
) -> tuple[list[Kpi], dict]:
    alta, p_alta = f.donde("f", FECHA_ALTA)
    mov, p_mov = f.donde("m", FECHA_MOV)
    con_centro = f"f.centro_key <> 0 AND {alta}"  # sin turno no hay extracción

    tasa = await conn.scalar(
        text(
            "SELECT round(100.0 * sum(f.reextraccion) / nullif(count(*), 0), 1) "  # noqa: S608
            f"FROM fact_estudio f WHERE {con_centro}"
        ),
        p_alta,
    )
    # Turnos dados = los perdidos (inasistencias) + el turno al que fue cada Estudio con Centro asignado.
    turnos = await _fila(
        conn,
        "SELECT coalesce(sum(f.inasistencias), 0) AS inasistencias, "  # noqa: S608
        "coalesce(sum(f.inasistencias), 0) + count(*) FILTER (WHERE f.centro_key <> 0) AS turnos "
        f"FROM fact_estudio f WHERE {alta}",
        p_alta,
    )
    peor = await _fila(
        conn,
        f"""
        SELECT c.centro, sum(f.reextraccion) AS reextracciones, count(*) AS estudios,
               round(100.0 * sum(f.reextraccion) / nullif(count(*), 0), 1) AS tasa
        FROM fact_estudio f JOIN dim_centro_extraccion c USING (centro_key)
        WHERE {con_centro}
        GROUP BY c.centro HAVING sum(f.reextraccion) > 0
        ORDER BY reextracciones DESC, tasa DESC, c.centro LIMIT 1
        """,  # noqa: S608
        p_alta,
    )
    perdida = await conn.scalar(
        text(
            "SELECT coalesce(round(sum(m.monto_usd), 2), 0) FROM fact_movimiento_financiero m "  # noqa: S608
            f"WHERE m.tipo_mov_key = {TIPO_PERDIDA} AND {mov}"
        ),
        p_mov,
    )
    kpis = [
        Kpi(
            id="tasa_reextraccion",
            titulo="Reextracciones",
            valor=_valor(tasa),
            unidad="%",
            contexto=_contexto_anio(f, "estudios con turno"),
        ),
        _kpi_pct(
            "inasistencias",
            "Inasistencias",
            turnos.get("inasistencias"),
            turnos.get("turnos"),
            _contexto_anio(f, "turnos dados"),
        ),
        Kpi(
            id="centro_mas_reextracciones",
            titulo="Centro con más reextracciones",
            valor=peor.get("centro"),
            unidad="centro",
            contexto=f"{peor['reextracciones']} de {peor['estudios']} estudios ({_coma(peor['tasa'])} %)"
            if peor
            else None,
        ),
        Kpi(
            id="perdida_inasistencias",
            titulo="Pérdida por inasistencias",
            valor=_valor(perdida),
            unidad="USD",
            contexto=_contexto_anio(f, "movimientos"),
        ),
    ]

    donde_prov, p_prov = con_centro, dict(p_alta)
    if provincia is not None:
        donde_prov += " AND c.provincia = :provincia"
        p_prov["provincia"] = provincia
    clave, etiqueta = NIVEL_CENTRO[nivel]
    series = {
        # Todos los centros con coordenadas (el filtro de provincia es para el drill-down, no para el mapa).
        "mapa": await _filas(
            conn,
            f"""
            SELECT c.centro, c.provincia, c.lat, c.lng, count(f.codigo_estudio) AS estudios,
                   coalesce(sum(f.reextraccion), 0) AS reextracciones,
                   round(100.0 * sum(f.reextraccion) / nullif(count(f.codigo_estudio), 0), 1) AS tasa
            FROM dim_centro_extraccion c
            LEFT JOIN fact_estudio f ON f.centro_key = c.centro_key AND {alta}
            WHERE c.centro_key <> 0 AND c.lat IS NOT NULL AND c.lng IS NOT NULL
            GROUP BY c.centro, c.provincia, c.lat, c.lng ORDER BY c.centro
            """,  # noqa: S608
            p_alta,
        ),
        "reextracciones": await _filas(
            conn,
            f"""
            SELECT {clave} AS clave, {etiqueta} AS etiqueta, count(*) AS estudios,
                   sum(f.reextraccion) AS reextracciones,
                   round(100.0 * sum(f.reextraccion) / nullif(count(*), 0), 1) AS tasa
            FROM fact_estudio f JOIN dim_centro_extraccion c USING (centro_key)
            WHERE {donde_prov}
            GROUP BY 1, 2 ORDER BY tasa DESC NULLS LAST, 2
            """,  # noqa: S608
            p_prov,
        ),
        "inasistencias_por_centro": await _filas(
            conn,
            f"""
            SELECT c.centro, sum(f.inasistencias) AS inasistencias,
                   sum(f.inasistencias) + count(*) AS turnos,
                   round(100.0 * sum(f.inasistencias) / nullif(sum(f.inasistencias) + count(*), 0), 1) AS tasa
            FROM fact_estudio f JOIN dim_centro_extraccion c USING (centro_key)
            WHERE {donde_prov}
            GROUP BY c.centro ORDER BY tasa DESC NULLS LAST, inasistencias DESC, c.centro
            """,  # noqa: S608
            p_prov,
        ),
    }
    return kpis, series


# ---------------------------------------------------------------------------------------------------------
# /diagnostico
# ---------------------------------------------------------------------------------------------------------


async def diagnostico(
    conn: AsyncConnection, f: Filtros, nivel_patologia: NivelPatologia, nivel_medico: NivelMedico
) -> tuple[list[Kpi], dict]:
    fin, p_fin = f.donde("f", FECHA_FIN)
    alta, p_alta = f.donde("f", FECHA_ALTA)

    totales = await _fila(
        conn,
        "SELECT round(100.0 * sum(f.positivo) / nullif(sum(f.finalizado), 0), 1) AS positividad, "  # noqa: S608
        f"coalesce(sum(f.tiene_vus), 0) AS vus, count(*) AS finalizados "
        f"FROM fact_estudio f WHERE f.finalizado = 1 AND {fin}",
        p_fin,
    )
    ingresados = await _fila(
        conn,
        "SELECT count(*) FILTER (WHERE pe.tipo_sospecha = 'Familiar') AS familiares, count(*) AS total "  # noqa: S608
        f"FROM fact_estudio f JOIN dim_perfil_estudio pe USING (perfil_key) WHERE {alta}",
        p_alta,
    )
    # Cuántas veces más positivos encuentra la sospecha familiar que la clínica (tasas sin redondear).
    razon = await conn.scalar(
        text(
            "SELECT round(CAST((1.0 * sum(f.positivo) FILTER (WHERE pe.tipo_sospecha = 'Familiar') "  # noqa: S608
            "/ nullif(sum(f.finalizado) FILTER (WHERE pe.tipo_sospecha = 'Familiar'), 0)) "
            "/ nullif(1.0 * sum(f.positivo) FILTER (WHERE pe.tipo_sospecha = 'Clínica') "
            "/ nullif(sum(f.finalizado) FILTER (WHERE pe.tipo_sospecha = 'Clínica'), 0), 0) AS numeric), 1) "
            "FROM fact_estudio f JOIN dim_perfil_estudio pe USING (perfil_key) "
            f"WHERE f.finalizado = 1 AND {fin}"
        ),
        p_fin,
    )
    kpis = [
        Kpi(
            id="positividad",
            titulo="Positividad",
            valor=totales.get("positividad"),
            unidad="%",
            contexto=_contexto_anio(f, "finalizados"),
        ),
        _kpi_pct(
            "vus",
            "Estudios con VUS",
            totales.get("vus"),
            totales.get("finalizados"),
            _contexto_anio(f, "finalizados"),
        ),
        _kpi_pct(
            "estudios_familiares",
            "Estudios por sospecha familiar",
            ingresados.get("familiares"),
            ingresados.get("total"),
            _contexto_anio(f, "ingresados"),
        ),
        Kpi(
            id="razon_familiar_clinica",
            titulo="Sospecha familiar vs clínica",
            valor=_valor(razon),
            unidad="veces",
            contexto=_contexto_anio(f, "positividad familiar / positividad clínica, finalizados"),
        ),
    ]
    tasa = "round(100.0 * sum(f.positivo) / nullif(sum(f.finalizado), 0), 1)"
    series = {
        "positividad": await _filas(
            conn,
            f"""
            SELECT {NIVEL_PATOLOGIA[nivel_patologia]} AS etiqueta, sum(f.finalizado) AS finalizados,
                   sum(f.positivo) AS positivos, {tasa} AS tasa
            FROM fact_estudio f JOIN dim_patologia pa USING (patologia_key)
            WHERE f.finalizado = 1 AND {fin}
            GROUP BY 1 ORDER BY tasa DESC NULLS LAST, 1
            """,  # noqa: S608
            p_fin,
        ),
        "por_sospecha": await _filas(
            conn,
            f"""
            SELECT pe.tipo_sospecha, sum(f.finalizado) AS finalizados, sum(f.positivo) AS positivos,
                   {tasa} AS tasa
            FROM fact_estudio f JOIN dim_perfil_estudio pe USING (perfil_key)
            WHERE f.finalizado = 1 AND {fin}
            GROUP BY 1 ORDER BY 1
            """,  # noqa: S608
            p_fin,
        ),
        "derivaciones": await _filas(
            conn,
            f"""
            SELECT {NIVEL_MEDICO[nivel_medico]} AS etiqueta, count(*) AS estudios,
                   sum(count(*)) OVER () AS total,
                   round(100.0 * count(*) / sum(count(*)) OVER (), 1) AS pct
            FROM fact_estudio f JOIN dim_medico md USING (medico_key)
            WHERE {alta}
            GROUP BY 1 ORDER BY 2 DESC, 1
            """,  # noqa: S608
            p_alta,
        ),
    }
    return kpis, series


async def estudios_positividad(
    conn: AsyncConnection, f: Filtros, nivel_patologia: NivelPatologia, valor: str
) -> list[dict[str, Any]]:
    """Drill-down de Positividad: Estudios finalizados de un grupo o patología (sin datos del Paciente)."""
    fin, p_fin = f.donde("f", FECHA_FIN)
    return await _filas(
        conn,
        f"""
        SELECT f.codigo_estudio, pa.patologia, f.positivo = 1 AS positivo, f.tiene_vus = 1 AS tiene_vus,
               md.medico, os.nombre_corto AS obra_social, f.fecha_resultado
        FROM fact_estudio f
        JOIN dim_patologia pa USING (patologia_key)
        JOIN dim_medico md USING (medico_key)
        JOIN dim_obra_social os USING (obra_social_key)
        WHERE f.finalizado = 1 AND {NIVEL_PATOLOGIA[nivel_patologia]} = :valor AND {fin}
        ORDER BY f.positivo DESC, f.codigo_estudio
        LIMIT 500
        """,  # noqa: S608
        {**p_fin, "valor": valor},
    )
