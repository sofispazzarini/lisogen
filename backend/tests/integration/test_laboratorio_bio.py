"""E21 Cargar datos crudos, E22 Solicitar nueva extracción, E27 Tomar Estudio, E28 Cargar Variantes y
E13 Consultar Resultado."""

import asyncio
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.domain.enums import (
    CanalNotif,
    EstadoEstudio,
    EstadoMuestra,
    MotivoReextraccion,
    OrigenGen,
    RolUsuario,
    TipoResultado,
)
from app.integrations.apigen_api import ApigenNoDisponible
from app.integrations.infra import StorageMemoria
from app.integrations.mock import VARIANTES_CONOCIDAS, BioinformaticaMock
from app.integrations.ports import ResultadoDiagnostico, VarianteExterna
from app.integrations.registro import Adaptadores, Integraciones
from app.models import (
    AuditoriaAcceso,
    CentroExtraccion,
    DatosCrudos,
    Estudio,
    EstudioGen,
    EstudioPatologia,
    Gen,
    Muestra,
    Notificacion,
    Paciente,
    Patologia,
    Resultado,
    SolicitudReextraccion,
    Usuario,
    Variante,
)
from app.schemas.roles import ResultadoEntrada
from app.seed.cargar import vaciar
from app.services.analisis import confirmar_resultado
from tests import factories, flujos
from tests.factories import headers
from tests.flujos import ok

GLA_PATOGENICA = "c.644A>G (p.Asn215Ser)"


async def _vincular(session: AsyncSession, estudio: Estudio, *codigos: str) -> None:
    for codigo in codigos:
        pid = await session.scalar(select(Patologia.id).where(Patologia.apigen_codigo == codigo))
        assert pid is not None
        session.add(EstudioPatologia(estudio_id=estudio.id, patologia_id=pid))


@pytest.mark.parametrize(
    ("genes", "esperado"),
    [
        (("GLA",), "NEGATIVO"),
        (("TP53",), "NO_EVALUABLE"),
    ],
)
async def test_distingue_cruce_vacio_de_genes_sin_variantes(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario],
    adaptadores: Adaptadores, genes: tuple[str, ...], esperado: str,
) -> None:
    estudio = await _tomado(cliente, session, demo, genes=genes)
    await _vincular(session, estudio, "FABRY")
    r = await ok(await cliente.post(
        f"/bioinformatico/estudios/{estudio.id}/resultado",
        json={"variantes": []}, headers=headers(demo[RolUsuario.BIOINFORMATICO]),
    ))
    assert r["tipo"] is None and r["formato"] == "POR_PATOLOGIA"
    patologia = r["patologias"][0]
    assert patologia["resultado"] == esperado
    paciente = await session.get(Paciente, estudio.paciente_id)
    assert paciente is not None
    medico_h = headers(demo[RolUsuario.MEDICO_TRATANTE])
    historial = await ok(await cliente.get(f"/medico/familias/{paciente.familia_codigo}", headers=medico_h))
    fila = historial["miembros"][0]["estudios"][0]
    assert fila["estado"] == "FINALIZADO" and fila["resultado"] is None
    assert fila["evaluaciones"] == r["patologias"]
    assert isinstance(adaptadores.storage, StorageMemoria)
    pdf = await adaptadores.storage.leer(clave=r["pdf_url"].removeprefix("memoria://").split("?")[0])
    if esperado == "NO_EVALUABLE":
        assert patologia["motivo"] == "El estudio no tiene genes evaluables para esta patología."
        assert "No se pudo evaluar ninguna de las patologías.".encode("cp1252") in pdf
    else:
        assert patologia["motivo"] is None and b"Fabry: Negativo" in pdf


@pytest.mark.parametrize(("copias", "esperado"), [(1, "PORTADOR"), (2, "POSITIVO"), (None, "NO_EVALUABLE")])
async def test_copias_se_representan_en_el_pedido_y_no_duplican_filas(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario],
    adaptadores: Adaptadores, copias: int | None, esperado: str,
) -> None:
    pedidos = []

    class Catalogo(BioinformaticaMock):
        async def resultado_diagnostico(
            self, *, codigo: str, grupo_id: str | None, variantes: list[str],
        ) -> ResultadoDiagnostico:
            pedidos.append((codigo, grupo_id, variantes))
            return await super().resultado_diagnostico(codigo=codigo, grupo_id=grupo_id, variantes=variantes)

    adaptadores.bioinformatica = Catalogo()
    estudio = await _tomado(cliente, session, demo, genes=("GAA",))
    await _vincular(session, estudio, "POMPE")
    variante = VARIANTES_CONOCIDAS["GAA"]
    r = await ok(await cliente.post(
        f"/bioinformatico/estudios/{estudio.id}/resultado",
        json={"variantes": [
            {"gen": "GAA", "nomenclatura": variante, "clasificacion": "PATOGENICA", "copias": copias},
        ]},
        headers=headers(demo[RolUsuario.BIOINFORMATICO]),
    ))
    assert r["patologias"][0]["resultado"] == esperado
    assert len(r["variantes"]) == 1 and r["variantes"][0]["copias"] == copias
    assert pedidos == ([("POMPE", None, [f"GAA:{variante}"] * copias)] if copias else [])


async def test_fallo_en_segunda_patologia_permita_reintentar_sin_duplicar(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario],
    adaptadores: Adaptadores,
) -> None:
    class Catalogo(BioinformaticaMock):
        falla = True
        pedidos: list[str]

        async def resultado_diagnostico(
            self, *, codigo: str, grupo_id: str | None, variantes: list[str],
        ) -> ResultadoDiagnostico:
            self.pedidos.append(codigo)
            if self.falla and codigo == "POMPE":
                raise ApigenNoDisponible()
            return await super().resultado_diagnostico(codigo=codigo, grupo_id=grupo_id, variantes=variantes)

    catalogo = Catalogo()
    catalogo.pedidos = []
    adaptadores.bioinformatica = catalogo
    estudio = await _tomado(cliente, session, demo, genes=("GLA", "GAA"))
    await _vincular(session, estudio, "FABRY", "POMPE")
    body = {"variantes": [
        {"gen": gen, "nomenclatura": VARIANTES_CONOCIDAS[gen], "clasificacion": "PATOGENICA", "copias": 1}
        for gen in ("GLA", "GAA")
    ]}
    url = f"/bioinformatico/estudios/{estudio.id}/resultado"
    h = headers(demo[RolUsuario.BIOINFORMATICO])
    r = await cliente.post(url, json=body, headers=h)
    assert r.status_code == 502 and catalogo.pedidos == ["FABRY", "POMPE"]
    assert await session.scalar(select(Resultado).where(Resultado.estudio_id == estudio.id)) is None
    assert await session.scalar(select(Variante)) is None
    aviso = select(Notificacion.id).where(Notificacion.asunto.contains("Finalizado"))
    assert await session.scalar(aviso) is None
    assert isinstance(adaptadores.storage, StorageMemoria)
    assert not any(k.startswith("resultado_pdf/") for k in adaptadores.storage.objetos)
    assert estudio.estado == EstadoEstudio.EN_ANALISIS

    catalogo.falla = False
    primero = await ok(await cliente.post(url, json=body, headers=h))
    segundo = await ok(await cliente.post(url, json=body, headers=h))
    assert primero == segundo
    assert [(p["codigo"], p["resultado"]) for p in primero["patologias"]] == [
        ("FABRY", "POSITIVO"), ("POMPE", "PORTADOR"),
    ]
    assert catalogo.pedidos == ["FABRY", "POMPE"] * 2
    assert sum(k.startswith("resultado_pdf/") for k in adaptadores.storage.objetos) == 1


async def test_confirmaciones_simultaneas_comparten_resultado(
    engine: AsyncEngine, adaptadores: Adaptadores,
) -> None:
    async with AsyncSession(engine, expire_on_commit=False) as preparacion:
        try:
            demo = await factories.seed(preparacion)
            medico = demo[RolUsuario.MEDICO_TRATANTE]
            bio = demo[RolUsuario.BIOINFORMATICO]
            paciente = await factories.paciente(preparacion, medico)
            estudio = await factories.estudio_en(
                preparacion, paciente, medico, EstadoEstudio.EN_ANALISIS, bioinformatico=bio,
            )
            await _vincular(preparacion, estudio, "FABRY")
            await preparacion.commit()

            async def confirmar() -> int:
                async with AsyncSession(engine, expire_on_commit=False) as session:
                    resultado = await confirmar_resultado(
                        session, Integraciones(session, adaptadores), bio, estudio.id,
                        ResultadoEntrada(variantes=[]),
                    )
                    await session.commit()
                    return resultado.id

            primero, segundo = await asyncio.wait_for(asyncio.gather(confirmar(), confirmar()), timeout=10)
            assert primero == segundo
            assert isinstance(adaptadores.storage, StorageMemoria)
            assert sum(k.startswith("resultado_pdf/") for k in adaptadores.storage.objetos) == 1
        finally:
            await preparacion.rollback()
            await vaciar(preparacion)
            await preparacion.commit()


@pytest.fixture
async def demo(session: AsyncSession) -> dict[RolUsuario, Usuario]:
    return await factories.seed(session)


async def _paciente_con_cuenta(session: AsyncSession, medico: Usuario) -> tuple[Paciente, Usuario]:
    p = await factories.paciente(session, medico)
    cuenta = await session.get(Usuario, p.usuario_id)
    assert cuenta is not None
    return p, cuenta


async def _en(
    session: AsyncSession, demo: dict[RolUsuario, Usuario], hasta: EstadoEstudio, **kw: Any
) -> Estudio:
    p = await factories.paciente(session, demo[RolUsuario.MEDICO_TRATANTE])
    return await factories.estudio_en(session, p, demo[RolUsuario.MEDICO_TRATANTE], hasta, **kw)


# --- E21 Cargar datos crudos ------------------------------------------------------------------


async def test_cargar_datos_crudos(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    admin, bio = demo[RolUsuario.ADMINISTRATIVO], demo[RolUsuario.BIOINFORMATICO]
    estudio = await _en(session, demo, EstadoEstudio.EN_VIAJE_COREA)
    m = await session.scalar(select(Muestra).where(Muestra.estudio_id == estudio.id))
    assert m is not None

    url = f"/administrativo/estudios/{estudio.id}/datos-crudos"
    r = await cliente.post(
        url, files={"archivo": ("vacio.fastq", b"", "application/octet-stream")}, headers=headers(admin)
    )
    assert r.status_code == 422 and r.json()["code"] == "ARCHIVO_VACIO"
    await ok(
        await cliente.post(
            url,
            files={"archivo": ("exoma.fastq.gz", b"@SEQ\nACGT\n", "application/gzip")},
            headers=headers(admin),
        )
    )
    assert await flujos.estado(cliente, admin, estudio.id) == "EN_ANALISIS_BIOINFORMATICA"
    crudos = await session.scalar(select(DatosCrudos).where(DatosCrudos.estudio_id == estudio.id))
    assert crudos is not None and crudos.cargado_por == admin.id
    await session.refresh(m)
    assert m.estado == EstadoMuestra.PROCESADA
    aviso = await session.scalar(
        select(Notificacion).where(Notificacion.usuario_id == bio.id, Notificacion.canal == CanalNotif.APP)
    )
    assert aviso is not None and estudio.codigo in aviso.asunto

    r = await cliente.post(
        url, files={"archivo": ("otra.fastq", b"ACGT", "application/octet-stream")}, headers=headers(admin)
    )
    assert r.status_code == 409 and r.json()["code"] == "ESTUDIO_SIN_MUESTRA_EN_COREA"


# --- E22 Solicitar nueva extracción -----------------------------------------------------------


async def test_reextraccion_por_adn_desnaturalizado(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    admin, medico = demo[RolUsuario.ADMINISTRATIVO], demo[RolUsuario.MEDICO_TRATANTE]
    p, cuenta = await _paciente_con_cuenta(session, medico)
    estudio = await factories.estudio_en(session, p, medico, EstadoEstudio.EN_VIAJE_COREA)
    await ok(
        await cliente.post(
            f"/administrativo/estudios/{estudio.id}/reextraccion",
            json={"motivo": "DESNATURALIZADA", "detalle": "Degradación en el transporte"},
            headers=headers(admin),
        )
    )
    assert await flujos.estado(cliente, admin, estudio.id) == "PAGADO"
    m = await session.scalar(select(Muestra).where(Muestra.estudio_id == estudio.id))
    assert m is not None
    await session.refresh(m)
    assert m.estado == EstadoMuestra.DESNATURALIZADA
    sol = await session.scalar(
        select(SolicitudReextraccion).where(SolicitudReextraccion.estudio_id == estudio.id)
    )
    assert (
        sol is not None
        and sol.motivo == MotivoReextraccion.DESNATURALIZADA
        and sol.solicitado_por == admin.id
    )
    destinatarios = set(
        await session.scalars(
            select(Notificacion.usuario_id).where(
                Notificacion.estudio_id == estudio.id, Notificacion.cuerpo.contains("desnaturalizó")
            )
        )
    )
    assert destinatarios == {cuenta.id, medico.id}

    # Mismo Estudio, sin costo: el Paciente saca un nuevo Turno y la nueva Muestra es la extracción 2
    from app.services.extracciones import registrar_extraccion

    centro = await session.scalar(select(CentroExtraccion.id).order_by(CentroExtraccion.id).limit(1))
    assert centro is not None
    dia = await flujos.proximo_dia_habil(session)
    turno = await flujos.sacar_turno(cliente, cuenta, estudio.id, centro, flujos.slot(dia, 12))
    nueva = await registrar_extraccion(session, turno["id"], Decimal("5"))
    assert nueva.nro_extraccion == 2


async def test_reextraccion_por_mala_calidad_con_volumen_bajo(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    """SUPUESTO S42: la Muestra de < 2 ml llegó a Corea; si llega con mala calidad, el Administrativo la
    vuelve atrás desde el Estudio con el motivo MALA_CALIDAD."""
    admin, medico = demo[RolUsuario.ADMINISTRATIVO], demo[RolUsuario.MEDICO_TRATANTE]
    p, cuenta = await _paciente_con_cuenta(session, medico)
    estudio = await factories.estudio_en(
        session, p, medico, EstadoEstudio.EN_VIAJE_COREA, volumen_ml=Decimal("1.5")
    )
    detalle = await ok(await cliente.get(f"/administrativo/estudios/{estudio.id}", headers=headers(admin)))
    assert detalle["muestra"] == {
        "nro_extraccion": 1,
        "volumen_ml": "1.50",
        "volumen_bajo": True,
        "estado": "EN_VIAJE_COREA",
    }
    await ok(
        await cliente.post(
            f"/administrativo/estudios/{estudio.id}/reextraccion",
            json={"motivo": "MALA_CALIDAD"},
            headers=headers(admin),
        )
    )
    assert await flujos.estado(cliente, admin, estudio.id) == "PAGADO"
    m = await session.scalar(select(Muestra).where(Muestra.estudio_id == estudio.id))
    assert m is not None
    await session.refresh(m)
    assert m.estado == EstadoMuestra.MALA_CALIDAD
    sol = await session.scalar(
        select(SolicitudReextraccion).where(SolicitudReextraccion.estudio_id == estudio.id)
    )
    assert sol is not None and sol.motivo == MotivoReextraccion.MALA_CALIDAD
    destinatarios = set(
        await session.scalars(
            select(Notificacion.usuario_id).where(
                Notificacion.estudio_id == estudio.id, Notificacion.cuerpo.contains("mala calidad")
            )
        )
    )
    assert destinatarios == {cuenta.id, medico.id}


async def test_reextraccion_motivo_invalido(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    estudio = await _en(session, demo, EstadoEstudio.EN_VIAJE_COREA)
    r = await cliente.post(
        f"/administrativo/estudios/{estudio.id}/reextraccion",
        json={"motivo": "VOLUMEN_INSUFICIENTE"},
        headers=headers(demo[RolUsuario.ADMINISTRATIVO]),
    )
    assert r.status_code == 422


async def test_reextraccion_solo_con_muestra_en_corea(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    estudio = await _en(session, demo, EstadoEstudio.EN_LAB_CENTRAL)
    r = await cliente.post(
        f"/administrativo/estudios/{estudio.id}/reextraccion",
        json={},
        headers=headers(demo[RolUsuario.ADMINISTRATIVO]),
    )
    assert r.status_code == 409


# --- E27 Tomar Estudio ------------------------------------------------------------------------


async def test_pendientes_urgentes_primero_y_tomar_con_lock_optimista(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    bio = demo[RolUsuario.BIOINFORMATICO]
    otro_bio = await factories.usuario(session, RolUsuario.BIOINFORMATICO)
    comun = await _en(session, demo, EstadoEstudio.EN_ANALISIS_BIOINFORMATICA)
    urgente = await _en(session, demo, EstadoEstudio.EN_ANALISIS_BIOINFORMATICA, urgente=True)

    pendientes = await ok(await cliente.get("/bioinformatico/pendientes", headers=headers(bio)))
    assert [e["id"] for e in pendientes] == [urgente.id, comun.id]
    version = pendientes[0]["version"]

    r = await cliente.post(
        f"/bioinformatico/estudios/{urgente.id}/tomar", json={"version": version - 1}, headers=headers(bio)
    )
    assert r.status_code == 409 and r.json()["code"] == "ESTUDIO_YA_TOMADO"
    tomado = await ok(
        await cliente.post(
            f"/bioinformatico/estudios/{urgente.id}/tomar", json={"version": version}, headers=headers(bio)
        )
    )
    assert tomado["estado"] == "EN_ANALISIS" and tomado["tomado_por_mi"] and tomado["datos_crudos_url"]

    # El otro Bioinformático ya no lo ve disponible y si intenta tomarlo con la versión vieja: 409
    pendientes = await ok(await cliente.get("/bioinformatico/pendientes", headers=headers(otro_bio)))
    assert [e["id"] for e in pendientes] == [comun.id]
    r = await cliente.post(
        f"/bioinformatico/estudios/{urgente.id}/tomar", json={"version": version}, headers=headers(otro_bio)
    )
    assert r.status_code == 409 and r.json()["code"] == "ESTUDIO_YA_TOMADO"
    r = await cliente.get(f"/bioinformatico/estudios/{urgente.id}", headers=headers(otro_bio))
    assert r.status_code == 403
    mios = await ok(await cliente.get("/bioinformatico/estudios", headers=headers(bio)))
    assert [e["id"] for e in mios] == [urgente.id]


# --- E28 Cargar Variantes y E13 Consultar Resultado -------------------------------------------


async def _tomado(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario], **kw: Any
) -> Estudio:
    bio = demo[RolUsuario.BIOINFORMATICO]
    estudio = await _en(session, demo, EstadoEstudio.EN_ANALISIS_BIOINFORMATICA, **kw)
    await ok(
        await cliente.post(
            f"/bioinformatico/estudios/{estudio.id}/tomar",
            json={"version": estudio.version},
            headers=headers(bio),
        )
    )
    return estudio


async def test_variantes_del_gen_desde_la_api(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    bio = demo[RolUsuario.BIOINFORMATICO]
    estudio = await _tomado(cliente, session, demo)
    variantes = await ok(
        await cliente.get(f"/bioinformatico/estudios/{estudio.id}/genes/gla/variantes", headers=headers(bio))
    )
    assert GLA_PATOGENICA in [v["nomenclatura"] for v in variantes] and len(variantes) == 3
    url = f"/bioinformatico/estudios/{estudio.id}/genes/gla/variantes"
    filtradas = await ok(await cliente.get(url, params={"q": "asn215ser", "limite": 1}, headers=headers(bio)))
    assert [v["nomenclatura"] for v in filtradas] == [GLA_PATOGENICA]
    segunda = await ok(await cliente.get(url, params={"limite": 1, "offset": 1}, headers=headers(bio)))
    assert segunda == variantes[1:2]
    assert await session.scalar(select(Variante.id).where(Variante.nomenclatura == GLA_PATOGENICA)) is None
    r = await cliente.get(f"/bioinformatico/estudios/{estudio.id}/genes/GAA/variantes", headers=headers(bio))
    assert r.status_code == 422 and r.json()["code"] == "GEN_NO_SOLICITADO"


@pytest.mark.parametrize(
    ("variantes", "tipo"),
    [
        ([], "NEGATIVO"),
        ([{"gen": "GLA", "nomenclatura": GLA_PATOGENICA, "clasificacion": "PATOGENICA"}], "POSITIVO"),
        (
            [{"gen": "GLA", "nomenclatura": GLA_PATOGENICA, "clasificacion": "SIGNIFICADO_INCIERTO"}],
            "NO_CONCLUYENTE",
        ),
        ([{"gen": "GLA", "nomenclatura": GLA_PATOGENICA, "clasificacion": "BENIGNA"}], "NEGATIVO"),
    ],
)
async def test_confirmar_resultado(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    demo: dict[RolUsuario, Usuario],
    variantes: list,
    tipo: str,
) -> None:
    bio, medico = demo[RolUsuario.BIOINFORMATICO], demo[RolUsuario.MEDICO_TRATANTE]
    p, cuenta = await _paciente_con_cuenta(session, medico)
    estudio = await factories.estudio_en(session, p, medico, EstadoEstudio.EN_ANALISIS_BIOINFORMATICA)
    await ok(
        await cliente.post(
            f"/bioinformatico/estudios/{estudio.id}/tomar",
            json={"version": estudio.version},
            headers=headers(bio),
        )
    )

    r = await cliente.get(f"/paciente/estudios/{estudio.id}/resultado", headers=headers(cuenta))
    assert r.status_code == 404  # todavía no hay Resultado

    url = f"/bioinformatico/estudios/{estudio.id}/resultado"
    r = await cliente.post(url, json={"variantes": variantes}, headers=headers(bio))
    if variantes and variantes[0]["clasificacion"] != "PATOGENICA":
        assert r.status_code == 409 and r.json()["code"] == "CLASIFICACION_DISCREPANTE"
        r = await cliente.post(
            url, json={"variantes": variantes, "aceptar_discrepancias": r.json()["huella"]},
            headers=headers(bio),
        )
    res = await ok(r)
    assert res["tipo"] == tipo and res["formato"] == "LOCAL"
    assert res["pdf_url"].startswith("memoria://resultado_pdf/")
    assert len((await session.scalars(select(Variante))).all()) == len(variantes)
    assert await flujos.estado(cliente, demo[RolUsuario.ADMINISTRATIVO], estudio.id) == "FINALIZADO"
    avisados = set(
        await session.scalars(
            select(Notificacion.usuario_id).where(
                Notificacion.estudio_id == estudio.id, Notificacion.asunto.contains("Finalizado")
            )
        )
    )
    assert avisados == {cuenta.id, medico.id}

    # E13: el Paciente consulta y descarga; cada lectura queda auditada
    resultado = await ok(
        await cliente.get(f"/paciente/estudios/{estudio.id}/resultado", headers=headers(cuenta))
    )
    assert resultado["tipo"] == tipo and len(resultado["variantes"]) == len(variantes)
    await ok(await cliente.get(f"/medico/estudios/{estudio.id}/resultado", headers=headers(medico)))
    lecturas = set(
        await session.scalars(
            select(AuditoriaAcceso.usuario_id).where(AuditoriaAcceso.accion == "VER_RESULTADO")
        )
    )
    assert {cuenta.id, medico.id} <= lecturas
    otro = await factories.usuario(session, RolUsuario.PACIENTE)
    assert (
        await cliente.get(f"/paciente/estudios/{estudio.id}/resultado", headers=headers(otro))
    ).status_code == 404


async def test_hallazgo_secundario_no_define_el_resultado(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    bio = demo[RolUsuario.BIOINFORMATICO]
    estudio = await _tomado(cliente, session, demo)
    brca1 = await session.scalar(select(Gen).where(Gen.simbolo == "BRCA1"))
    assert brca1 is not None
    session.add(EstudioGen(estudio_id=estudio.id, gen_id=brca1.id, origen=OrigenGen.HALLAZGO_SECUNDARIO))
    await session.flush()
    res = await ok(
        await cliente.post(
            f"/bioinformatico/estudios/{estudio.id}/resultado",
            json={
                "variantes": [
                    {
                        "gen": "BRCA1",
                        "nomenclatura": "c.68_69del (p.Glu23ValfsTer17)",
                        "clasificacion": "PATOGENICA",
                    }
                ]
            },
            headers=headers(bio),
        )
    )
    assert res["tipo"] == "NEGATIVO"  # SUPUESTO S5
    assert res["variantes"][0]["hallazgo_secundario"] is True
    assert res["secundarios"] is None


@pytest.mark.parametrize(
    ("genes", "variantes", "esperado"),
    [
        (("BRCA2",), (), "COMPLETA"),
        (("BRCA1",), ("BRCA1",), "NO_CONCLUYENTE"),
        (("BRCA1", "BRCA2"), ("BRCA1", "BRCA2"), "PARCIAL"),
    ],
)
async def test_secundarios_solicitados(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    demo: dict[RolUsuario, Usuario],
    adaptadores: Adaptadores,
    genes: tuple[str, ...],
    variantes: tuple[str, ...],
    esperado: str,
) -> None:
    class Catalogo(BioinformaticaMock):
        async def herencias_secundarios(self) -> dict[str, str]:
            return {"BRCA1": "autosomica_recesiva", "BRCA2": "autosomica_dominante"}

    adaptadores.bioinformatica = Catalogo()
    estudio = await _tomado(cliente, session, demo)
    estudio.evalua_hallazgos_secundarios = True
    for gen in await session.scalars(select(Gen).where(Gen.simbolo.in_(genes))):
        session.add(EstudioGen(estudio_id=estudio.id, gen_id=gen.id, origen=OrigenGen.HALLAZGO_SECUNDARIO))
    res = await ok(await cliente.post(
        f"/bioinformatico/estudios/{estudio.id}/resultado",
        json={"variantes": [
            {"gen": gen, "nomenclatura": VARIANTES_CONOCIDAS[gen], "clasificacion": "PATOGENICA"}
            for gen in variantes
        ]},
        headers=headers(demo[RolUsuario.BIOINFORMATICO]),
    ))
    secundarios = res["secundarios"]
    assert secundarios["estado"] == esperado
    assert [h["gen"] for h in secundarios["hallazgos"]] == (["BRCA2"] if esperado == "PARCIAL" else [])
    assert [g["gen"] for g in secundarios["no_evaluables"]] == ([] if esperado == "COMPLETA" else ["BRCA1"])


async def test_historial_familiar_conserva_conclusion_historica(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    bio = demo[RolUsuario.BIOINFORMATICO]
    paciente = await factories.paciente(session, medico)
    estudio = await factories.estudio_finalizado(session, paciente, medico, bio)
    session.add(Resultado(estudio_id=estudio.id, tipo=TipoResultado.POSITIVO, confirmado_por=bio.id))
    await session.flush()

    historial = await ok(
        await cliente.get(f"/medico/familias/{paciente.familia_codigo}", headers=headers(medico))
    )
    fila = historial["miembros"][0]["estudios"][0]
    assert fila["formato_resultado"] == "HISTORICO"
    assert fila["resultado"] == "POSITIVO"
    assert fila["evaluaciones"] == []


async def test_resultado_validaciones(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    bio = demo[RolUsuario.BIOINFORMATICO]
    sin_tomar = await _en(session, demo, EstadoEstudio.EN_ANALISIS_BIOINFORMATICA)
    r = await cliente.post(
        f"/bioinformatico/estudios/{sin_tomar.id}/resultado", json={"variantes": []}, headers=headers(bio)
    )
    assert r.status_code == 409 and r.json()["code"] == "ESTUDIO_NO_EN_ANALISIS"

    estudio = await _tomado(cliente, session, demo)
    url = f"/bioinformatico/estudios/{estudio.id}/resultado"
    casos = [
        ([{"gen": "GLA", "nomenclatura": "c.1A>T", "clasificacion": "PATOGENICA"}], "VARIANTE_DESCONOCIDA"),
        ([{"gen": "TP53", "nomenclatura": "c.1A>T", "clasificacion": "PATOGENICA"}], "GEN_NO_SOLICITADO"),
        (
            [{"gen": "GLA", "nomenclatura": GLA_PATOGENICA, "clasificacion": "PATOGENICA"}] * 2,
            "VARIANTE_REPETIDA",
        ),
    ]
    for variantes, code in casos:
        r = await cliente.post(url, json={"variantes": variantes}, headers=headers(bio))
        assert r.status_code == 422 and r.json()["code"] == code
    otro_bio = await factories.usuario(session, RolUsuario.BIOINFORMATICO)
    r = await cliente.post(url, json={"variantes": []}, headers=headers(otro_bio))
    assert r.status_code == 403


async def test_confirmar_resultado_revierte_si_falla_el_catalogo(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    demo: dict[RolUsuario, Usuario],
    adaptadores: Adaptadores,
) -> None:
    class CatalogoCaido(BioinformaticaMock):
        async def variante_exacta(self, *, gen: str, nomenclatura: str) -> VarianteExterna | None:
            if nomenclatura != GLA_PATOGENICA:
                raise ApigenNoDisponible()
            return await super().variante_exacta(gen=gen, nomenclatura=nomenclatura)

    adaptadores.bioinformatica = CatalogoCaido()
    bio = demo[RolUsuario.BIOINFORMATICO]
    estudio = await _tomado(cliente, session, demo)
    url = f"/bioinformatico/estudios/{estudio.id}/resultado"
    primera = {"gen": "GLA", "nomenclatura": GLA_PATOGENICA, "clasificacion": "BENIGNA"}
    segunda = {**primera, "nomenclatura": "c.1A>T"}
    r = await cliente.post(url, json={"variantes": [primera, segunda]}, headers=headers(bio))
    assert r.status_code == 502 and r.json()["code"] == "APIGEN_NO_DISPONIBLE"
    assert await session.scalar(select(Resultado.id).where(Resultado.estudio_id == estudio.id)) is None
    assert await session.scalar(select(Variante.id)) is None
    conflicto = await cliente.post(url, json={"variantes": [primera]}, headers=headers(bio))
    assert conflicto.status_code == 409
    reintento = await ok(await cliente.post(
        url, json={"variantes": [primera], "aceptar_discrepancias": conflicto.json()["huella"]},
        headers=headers(bio),
    ))
    assert reintento["tipo"] == "NEGATIVO"
