"""`/api/bi`: tablero de BI. Lee el DW real (`lisogen_dw`) con el rol bi_reader (DW_LECTURA_URL).

Se saltean solos si el DW no está disponible (sin rol, sin base o sin una corrida del ETL). Los usuarios
salen de la base de test; los datos del tablero, del DW tal como lo dejó la última corrida del ETL."""

from typing import Any

import httpx
import pytest
from asyncpg import PostgresError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bi.db import get_lectura_engine
from app.domain.enums import RolUsuario
from app.models import Usuario
from tests import factories
from tests.factories import headers

PAGINAS = {
    "/api/bi/pulso": {"ingresos_finalizados", "interno_externo", "caja_mensual"},
    "/api/bi/cuellos": {"dias_por_estado", "abiertos_por_mes", "estancados"},
    "/api/bi/plata": {"caja", "deuda_por_os", "rechazo_por_os", "cupones_por_medico"},
    "/api/bi/logistica": {"mapa", "reextracciones", "inasistencias_por_centro"},
    "/api/bi/diagnostico": {"positividad", "por_sospecha", "derivaciones"},
}


@pytest.fixture(scope="module", autouse=True)
async def dw_disponible() -> None:
    try:
        async with get_lectura_engine().connect() as conn:
            corridas = await conn.scalar(text("SELECT count(*) FROM etl_corrida"))
            estudios = await conn.scalar(text("SELECT count(*) FROM fact_estudio"))
    except (OSError, SQLAlchemyError, PostgresError) as e:
        pytest.skip(f"DW no disponible con bi_reader: {type(e).__name__}")
    if not corridas or not estudios:
        pytest.skip("El DW no tiene una corrida del ETL con Estudios")


async def _sql(consulta: str, **params: Any) -> Any:
    async with get_lectura_engine().connect() as conn:
        return await conn.scalar(text(consulta), params)


@pytest.fixture
async def gerente(session: AsyncSession) -> Usuario:
    return await factories.usuario(session, RolUsuario.GERENTE_MEDICO)


async def _get(cliente: httpx.AsyncClient, u: Usuario, ruta: str, **params: Any) -> dict[str, Any]:
    r = await cliente.get(ruta, params=params, headers=headers(u))
    assert r.status_code == 200, r.text
    datos: dict[str, Any] = r.json()
    return datos


def _kpi(datos: dict[str, Any], kpi_id: str) -> Any:
    return next(k["valor"] for k in datos["kpis"] if k["id"] == kpi_id)


def _fila(filas: list[dict[str, Any]], **campos: Any) -> dict[str, Any]:
    return next(f for f in filas if all(f[k] == v for k, v in campos.items()))


async def test_filtros(cliente: httpx.AsyncClient, gerente: Usuario) -> None:
    datos = await _get(cliente, gerente, "/api/bi/filtros")
    assert set(datos) == {"anios", "meses", "grupos", "patologias", "obras_sociales"}
    assert [m["key"] for m in datos["meses"]] == list(range(1, 13))
    assert set(datos["grupos"]) == {p["grupo"] for p in datos["patologias"]}
    assert datos["anios"] == sorted(datos["anios"])
    assert all(p["key"] != 0 for p in datos["patologias"])
    assert all(o["key"] != 0 for o in datos["obras_sociales"])
    assert {"key", "etiqueta", "grupo"} <= set(datos["patologias"][0])
    assert {"key", "etiqueta", "obra_social_completo", "tipo"} <= set(datos["obras_sociales"][0])


@pytest.mark.parametrize("ruta", list(PAGINAS))
async def test_forma_de_cada_pagina(cliente: httpx.AsyncClient, gerente: Usuario, ruta: str) -> None:
    datos = await _get(cliente, gerente, ruta)
    assert set(datos) == {"meta", "kpis", "series"}
    assert datos["meta"]["corte"] is not None
    assert {"anio", "patologia_key", "obra_social_key"} <= set(datos["meta"]["filtros"])
    assert all({"id", "titulo", "valor", "unidad", "contexto"} == set(k) for k in datos["kpis"])
    assert set(datos["series"]) == PAGINAS[ruta]


@pytest.mark.parametrize(
    ("ruta", "params"),
    [
        ("/api/bi/cuellos", {"nivel": "estado"}),
        ("/api/bi/plata", {"nivel": "mes", "anio_padre": 2026, "trimestre_padre": 4}),
        ("/api/bi/logistica", {"nivel": "centro"}),
        ("/api/bi/diagnostico", {"nivel_patologia": "patologia", "nivel_medico": "medico"}),
    ],
)
async def test_niveles_validos(
    cliente: httpx.AsyncClient, gerente: Usuario, ruta: str, params: dict[str, Any]
) -> None:
    datos = await _get(cliente, gerente, ruta, **params)
    assert datos["meta"]["nivel"]


@pytest.mark.parametrize(
    ("ruta", "params"),
    [
        ("/api/bi/cuellos", {"nivel": "xx"}),
        ("/api/bi/plata", {"nivel": "semana"}),
        ("/api/bi/logistica", {"nivel": "centro; DROP TABLE fact_estudio"}),
        ("/api/bi/diagnostico", {"nivel_medico": "matricula"}),
        ("/api/bi/plata", {"trimestre_padre": 5}),
        ("/api/bi/pulso", {"anio": "dos mil"}),
    ],
)
async def test_parametro_invalido_422(
    cliente: httpx.AsyncClient, gerente: Usuario, ruta: str, params: dict[str, Any]
) -> None:
    r = await cliente.get(ruta, params=params, headers=headers(gerente))
    assert r.status_code == 422
    assert r.json()["code"] == "DATOS_INVALIDOS"


@pytest.mark.parametrize("rol", [RolUsuario.MEDICO_TRATANTE, RolUsuario.ADMINISTRATIVO])
async def test_sin_rol_gerente_403(
    cliente: httpx.AsyncClient, session: AsyncSession, rol: RolUsuario
) -> None:
    otro = await factories.usuario(session, rol)
    for ruta in ["/api/bi/filtros", *PAGINAS]:
        r = await cliente.get(ruta, headers=headers(otro))
        assert r.status_code == 403, ruta
        assert r.json()["code"] == "SIN_PERMISO"


async def test_sin_token_401(cliente: httpx.AsyncClient) -> None:
    assert (await cliente.get("/api/bi/pulso")).status_code == 401


async def test_filtro_swiss_sube_mediana_de_autorizacion(
    cliente: httpx.AsyncClient, gerente: Usuario
) -> None:
    obras = (await _get(cliente, gerente, "/api/bi/filtros"))["obras_sociales"]
    swiss = next((o["key"] for o in obras if o["etiqueta"] == "Swiss Medical"), None)
    if swiss is None:
        pytest.skip("El DW no tiene Swiss Medical (cargar el ETL desde lisogen_bi)")
    todos = await _get(cliente, gerente, "/api/bi/cuellos", nivel="estado")
    solo_swiss = await _get(cliente, gerente, "/api/bi/cuellos", nivel="estado", obra_social_key=swiss)
    clave = {"clave": "PENDIENTE_AUTORIZACION"}
    mediana = _fila(todos["series"]["dias_por_estado"], **clave)["mediana"]
    mediana_swiss = _fila(solo_swiss["series"]["dias_por_estado"], **clave)["mediana"]
    assert mediana_swiss > mediana
    assert solo_swiss["meta"]["filtros"]["obra_social_key"] == [swiss]


async def test_filtro_anio_cambia_la_caja(cliente: httpx.AsyncClient, gerente: Usuario) -> None:
    anios = (await _get(cliente, gerente, "/api/bi/filtros"))["anios"]
    total = _kpi(await _get(cliente, gerente, "/api/bi/plata"), "caja")
    por_anio = [_kpi(await _get(cliente, gerente, "/api/bi/plata", anio=a), "caja") for a in anios]
    assert sum(por_anio) == pytest.approx(total, abs=0.01 * len(anios))
    if len(anios) > 1:
        assert all(c < total for c in por_anio)


async def test_etapa_filtra_estados(cliente: httpx.AsyncClient, gerente: Usuario) -> None:
    etapas = (await _get(cliente, gerente, "/api/bi/cuellos", nivel="etapa"))["series"]["dias_por_estado"]
    etapa = etapas[0]["clave"]
    estados = await _get(cliente, gerente, "/api/bi/cuellos", nivel="estado", etapa=etapa)
    filas = estados["series"]["dias_por_estado"]
    assert filas
    assert sum(f["n"] for f in filas) == etapas[0]["n"]


async def test_cruce_con_sql_directo(cliente: httpx.AsyncClient, gerente: Usuario) -> None:
    pulso = await _get(cliente, gerente, "/api/bi/pulso")
    assert _kpi(pulso, "pct_externo") == float(
        await _sql(
            "SELECT round(100.0 * sum(dias_externos) / sum(dias_total), 1) "
            "FROM fact_estudio WHERE finalizado = 1"
        )
    )
    cuellos = await _get(cliente, gerente, "/api/bi/cuellos", nivel="estado")
    estancados = await _sql("SELECT count(DISTINCT codigo_estudio) FROM fact_paso_estado WHERE estancado = 1")
    en_curso = await _sql("SELECT sum(en_curso) FROM fact_estudio")
    assert _kpi(cuellos, "estancados_hoy") == round(100.0 * estancados / en_curso, 1)
    contexto = next(k["contexto"] for k in cuellos["kpis"] if k["id"] == "estancados_hoy")
    assert contexto.startswith(f"{estancados} de ")
    por_pagar = _fila(cuellos["series"]["dias_por_estado"], clave="POR_PAGAR")
    for campo, q in (("mediana", 0.5), ("p90", 0.9)):
        esperado = await _sql(
            "SELECT round(CAST(percentile_cont(CAST(:q AS float8)) WITHIN GROUP (ORDER BY dias_en_estado) "
            "AS numeric), 1) FROM fact_paso_estado JOIN dim_estado USING (estado_key) "
            "WHERE en_curso = 0 AND codigo = 'POR_PAGAR'",
            q=q,
        )
        assert por_pagar[campo] == float(esperado)
    assert _kpi(cuellos, "mediana_por_pagar") == por_pagar["mediana"]
    plata = await _get(cliente, gerente, "/api/bi/plata")
    assert _kpi(plata, "deuda_total") == float(await _sql("SELECT sum(deuda_actual) FROM fact_estudio"))
    caja_2026 = _kpi(await _get(cliente, gerente, "/api/bi/plata", anio=2026), "caja")
    assert caja_2026 == float(
        await _sql(
            "SELECT coalesce(sum(monto_usd), 0) FROM fact_movimiento_financiero "
            "JOIN dim_tipo_movimiento USING (tipo_mov_key) "
            "WHERE naturaleza = 'Ingreso' AND fecha_key / 10000 = 2026"
        )
    )


async def test_bi_reader_no_puede_escribir() -> None:
    async with get_lectura_engine().connect() as conn:
        with pytest.raises(DBAPIError, match="permission denied"):
            await conn.execute(
                text("INSERT INTO etl_corrida (corte, filas) VALUES (now(), CAST('{}' AS jsonb))")
            )
        await conn.rollback()
        with pytest.raises(DBAPIError, match="permission denied"):
            await conn.execute(text("DELETE FROM fact_estudio"))


async def test_obra_social_con_nombre_corto_y_completo(cliente: httpx.AsyncClient, gerente: Usuario) -> None:
    filtros = await _get(cliente, gerente, "/api/bi/filtros")
    ospacp = _fila(filtros["obras_sociales"], etiqueta="OSPACP")
    assert ospacp["obra_social_completo"] == "Obra Social del Personal Auxiliar de Casas Particulares"

    plata = await _get(cliente, gerente, "/api/bi/plata")
    for serie in ("deuda_por_os", "rechazo_por_os"):
        for fila in plata["series"][serie]:
            assert len(fila["obra_social"]) <= 30
            assert fila["obra_social_completo"]
    cuellos = await _get(cliente, gerente, "/api/bi/cuellos")
    assert all(f["obra_social_completo"] for f in cuellos["series"]["estancados"])


async def test_solo_el_mes_del_corte_es_parcial(cliente: httpx.AsyncClient, gerente: Usuario) -> None:
    pulso = await _get(cliente, gerente, "/api/bi/pulso")
    corte = pulso["meta"]["corte"]  # 2026-12-14: diciembre no está completo
    mes_corte = corte[:7]
    for serie in ("ingresos_finalizados", "caja_mensual"):
        parciales = [f["mes"] for f in pulso["series"][serie] if f["parcial"]]
        assert parciales == [mes_corte], serie
    cuellos = await _get(cliente, gerente, "/api/bi/cuellos")
    assert {f["mes"] for f in cuellos["series"]["abiertos_por_mes"] if f["parcial"]} == {mes_corte}

    meses = await _get(cliente, gerente, "/api/bi/plata", nivel="mes", anio_padre=2026, trimestre_padre=4)
    assert {f["periodo"] for f in meses["series"]["caja"] if f["parcial"]} == {mes_corte}
    anios = await _get(cliente, gerente, "/api/bi/plata")
    assert not any(f["parcial"] for f in anios["series"]["caja"])


async def test_razon_familiar_clinica(cliente: httpx.AsyncClient, gerente: Usuario) -> None:
    datos = await _get(cliente, gerente, "/api/bi/diagnostico")
    sospecha = {f["tipo_sospecha"]: f for f in datos["series"]["por_sospecha"]}
    razon = _kpi(datos, "razon_familiar_clinica")
    assert razon == pytest.approx(sospecha["Familiar"]["tasa"] / sospecha["Clínica"]["tasa"], abs=0.1)
    assert razon > 1
    # Sin finalizados en el año: el denominador es 0 y la razón no existe.
    vacio = await _get(cliente, gerente, "/api/bi/diagnostico", anio=2099)
    assert _kpi(vacio, "razon_familiar_clinica") is None


async def test_drill_down_positividad(cliente: httpx.AsyncClient, gerente: Usuario) -> None:
    for nivel in ("grupo", "patologia"):
        datos = await _get(cliente, gerente, "/api/bi/diagnostico", nivel_patologia=nivel)
        fila = datos["series"]["positividad"][0]
        drill = await _get(
            cliente, gerente, "/api/bi/diagnostico/estudios", nivel_patologia=nivel, valor=fila["etiqueta"]
        )
        estudios = drill["estudios"]
        assert len(estudios) == min(fila["finalizados"], 500)
        assert sum(e["positivo"] for e in estudios) == fila["positivos"]
        assert all(
            set(e)
            == {
                "codigo_estudio",
                "patologia",
                "positivo",
                "tiene_vus",
                "medico",
                "obra_social",
                "fecha_resultado",
            }
            for e in estudios
        )
    nada = await _get(cliente, gerente, "/api/bi/diagnostico/estudios", valor="No existe")
    assert nada["estudios"] == []


async def test_filtros_con_varios_valores(cliente: httpx.AsyncClient, gerente: Usuario) -> None:
    opciones = await _get(cliente, gerente, "/api/bi/filtros")
    total = _kpi(await _get(cliente, gerente, "/api/bi/plata"), "caja")
    # Varios años juntos = la suma de cada año.
    anios = opciones["anios"]
    por_anio = [_kpi(await _get(cliente, gerente, "/api/bi/plata", anio=a), "caja") for a in anios]
    juntos = _kpi(await _get(cliente, gerente, "/api/bi/plata", anio=anios), "caja")
    assert juntos == pytest.approx(sum(por_anio), abs=0.01 * len(anios))
    # Los 12 meses juntos = sin filtro de mes; un solo mes, menos.
    assert _kpi(
        await _get(cliente, gerente, "/api/bi/plata", mes=list(range(1, 13))), "caja"
    ) == pytest.approx(total, abs=0.01)
    assert _kpi(await _get(cliente, gerente, "/api/bi/plata", mes=3), "caja") < total
    # Un grupo = todas sus patologías.
    grupo = opciones["grupos"][0]
    keys = [p["key"] for p in opciones["patologias"] if p["grupo"] == grupo]
    por_grupo = await _get(cliente, gerente, "/api/bi/diagnostico", grupo=grupo)
    por_keys = await _get(cliente, gerente, "/api/bi/diagnostico", patologia_key=keys)
    assert por_grupo["kpis"] == por_keys["kpis"]
    assert por_grupo["series"]["positividad"] == por_keys["series"]["positividad"]
    assert por_grupo["meta"]["filtros"]["grupo"] == [grupo]
