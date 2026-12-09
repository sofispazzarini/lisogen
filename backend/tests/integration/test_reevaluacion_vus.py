"""Punto 11: reevaluación anual por VUS con reloj controlado y datos ficticios."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import (
    EstadoEstudio,
    EstadoReevaluacionVus,
    OrigenGen,
    RolUsuario,
    TipoEstudio,
)
from app.domain.reglas import TZ_AR
from app.integrations.infra import StorageMemoria
from app.integrations.mock import VARIANTES_CONOCIDAS, BioinformaticaMock
from app.integrations.ports import VarianteExterna
from app.integrations.registro import Adaptadores, Integraciones
from app.jobs import tareas
from app.models import (
    Estudio,
    EstudioGen,
    EstudioPatologia,
    Gen,
    Notificacion,
    Patologia,
    ReevaluacionVus,
    Resultado,
    Usuario,
)
from app.services import analisis, comun, reevaluaciones, transiciones
from tests import factories
from tests.factories import headers
from tests.flujos import ok


@pytest.fixture
async def demo(session: AsyncSession) -> dict[RolUsuario, Usuario]:
    return await factories.seed(session)


@pytest.fixture
def ints(session: AsyncSession, adaptadores: Adaptadores) -> Integraciones:
    return Integraciones(session, adaptadores)


def _fijar_reloj(monkeypatch: pytest.MonkeyPatch, momento: datetime) -> None:
    utc = momento.astimezone(UTC)
    for modulo in (comun, analisis, reevaluaciones, transiciones, tareas):
        if hasattr(modulo, "ahora"):
            monkeypatch.setattr(modulo, "ahora", lambda _m=utc: _m)


async def _patologia_id(session: AsyncSession, codigo: str) -> int:
    pid = await session.scalar(select(Patologia.id).where(Patologia.apigen_codigo == codigo))
    assert pid is not None
    return pid


async def _estudio_en_analisis(
    session: AsyncSession,
    demo: dict[RolUsuario, Usuario],
    *,
    genes: tuple[str, ...],
    codigos_patologia: tuple[str, ...],
    secundarios: tuple[str, ...] = (),
) -> Estudio:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    bio = demo[RolUsuario.BIOINFORMATICO]
    paciente = await factories.paciente(session, medico)
    estudio = await factories.estudio_en(
        session, paciente, medico, EstadoEstudio.EN_ANALISIS, bioinformatico=bio, genes=genes
    )
    if secundarios:
        estudio.evalua_hallazgos_secundarios = True
        for simbolo in secundarios:
            gen = await session.scalar(select(Gen).where(Gen.simbolo == simbolo))
            if gen is None:
                gen = Gen(simbolo=simbolo)
                session.add(gen)
                await session.flush()
            session.add(
                EstudioGen(estudio_id=estudio.id, gen_id=gen.id, origen=OrigenGen.HALLAZGO_SECUNDARIO)
            )
    for codigo in codigos_patologia:
        pid = await _patologia_id(session, codigo)
        session.add(EstudioPatologia(estudio_id=estudio.id, patologia_id=pid))
    await session.flush()
    return estudio


async def _variante_mock(adaptadores: Adaptadores, gen: str, clasif_apigen: str) -> str:
    variantes = await adaptadores.bioinformatica.variantes_por_gen(gen=gen)
    return next(v.nomenclatura for v in variantes if v.clasificacion == clasif_apigen)


async def _genes_de(session: AsyncSession, estudio_id: int) -> set[str]:
    return set(
        await session.scalars(
            select(Gen.simbolo)
            .join(EstudioGen, EstudioGen.gen_id == Gen.id)
            .where(EstudioGen.estudio_id == estudio_id)
        )
    )


async def test_reevaluacion_vus_antes_al_vencer_sin_duplicados_y_genes_historicos(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    ints: Integraciones,
    adaptadores: Adaptadores,
    demo: dict[RolUsuario, Usuario],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bio = demo[RolUsuario.BIOINFORMATICO]
    t0 = datetime(2026, 6, 15, 10, 30, tzinfo=TZ_AR)
    _fijar_reloj(monkeypatch, t0)

    class CatalogoEvolutivo(BioinformaticaMock):
        sumar_gen_nuevo = False

        async def genes_por_patologia(self, *, codigo: str, grupo_id: str | None = None) -> list[str]:
            base = await super().genes_por_patologia(codigo=codigo, grupo_id=grupo_id)
            if self.sumar_gen_nuevo and codigo == "POMPE":
                return [*base, "GAA2"]
            return base

    catalogo = CatalogoEvolutivo()
    adaptadores.bioinformatica = catalogo

    estudio = await _estudio_en_analisis(session, demo, genes=("GAA",), codigos_patologia=("POMPE",))
    pompe_id = await _patologia_id(session, "POMPE")
    gaa_vus = await _variante_mock(adaptadores, "GAA", "vus")

    res = await ok(
        await cliente.post(
            f"/bioinformatico/estudios/{estudio.id}/resultado",
            json={
                "variantes": [
                    {"gen": "GAA", "nomenclatura": gaa_vus, "clasificacion": "SIGNIFICADO_INCIERTO"}
                ],
                "patologias_sin_resolver_por_vus": [pompe_id],
            },
            headers=headers(bio),
        )
    )
    assert res["patologias"][0]["sin_resolver_por_vus"] is True
    assert res["patologias"][0]["genes_evaluados"] == ["GAA"]

    prog = await session.scalar(
        select(ReevaluacionVus).where(ReevaluacionVus.estudio_origen_id == estudio.id)
    )
    assert prog is not None
    assert prog.programada_para == datetime(2027, 6, 15, 10, 30, tzinfo=TZ_AR).astimezone(UTC)

    # Instante anterior al vencimiento: no activa nada.
    _fijar_reloj(monkeypatch, datetime(2027, 6, 15, 10, 29, 59, tzinfo=TZ_AR))
    assert await tareas.procesar_reevaluaciones_vus(session, ints) == 0
    pendientes_antes = await ok(await cliente.get("/bioinformatico/pendientes", headers=headers(bio)))
    assert pendientes_antes == []

    # Al año, aunque el catálogo de Apigen sume un gen nuevo, se reutilizan los genes históricos.
    catalogo.sumar_gen_nuevo = True
    _fijar_reloj(monkeypatch, datetime(2027, 6, 15, 10, 30, 0, tzinfo=TZ_AR))
    assert await tareas.procesar_reevaluaciones_vus(session, ints) == 1
    # Reejecución inmediata: idempotente, sin duplicados.
    assert await tareas.procesar_reevaluaciones_vus(session, ints) == 0

    pendientes = await ok(await cliente.get("/bioinformatico/pendientes", headers=headers(bio)))
    assert len(pendientes) == 1
    nuevo = pendientes[0]
    assert nuevo["tipo"] == TipoEstudio.REANALISIS.value
    assert nuevo["estado"] == EstadoEstudio.EN_ANALISIS_BIOINFORMATICA.value
    assert nuevo["patologias"] == ["Pompe"]

    reanalisis = await session.get(Estudio, nuevo["id"])
    assert reanalisis is not None and reanalisis.estudio_origen_id == estudio.id
    assert await _genes_de(session, reanalisis.id) == {"GAA"}

    aviso = await session.scalar(
        select(Notificacion).where(
            Notificacion.usuario_id == bio.id,
            Notificacion.estudio_id == reanalisis.id,
        )
    )
    assert aviso is not None


async def test_bisiesto_29_de_febrero_vence_el_28_de_febrero(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    ints: Integraciones,
    adaptadores: Adaptadores,
    demo: dict[RolUsuario, Usuario],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bio = demo[RolUsuario.BIOINFORMATICO]
    _fijar_reloj(monkeypatch, datetime(2024, 2, 29, 14, 15, tzinfo=TZ_AR))

    estudio = await _estudio_en_analisis(session, demo, genes=("GAA",), codigos_patologia=("POMPE",))
    pompe_id = await _patologia_id(session, "POMPE")
    gaa_vus = await _variante_mock(adaptadores, "GAA", "vus")

    await ok(
        await cliente.post(
            f"/bioinformatico/estudios/{estudio.id}/resultado",
            json={
                "variantes": [
                    {"gen": "GAA", "nomenclatura": gaa_vus, "clasificacion": "SIGNIFICADO_INCIERTO"}
                ],
                "patologias_sin_resolver_por_vus": [pompe_id],
            },
            headers=headers(bio),
        )
    )

    _fijar_reloj(monkeypatch, datetime(2025, 2, 28, 14, 14, 59, tzinfo=TZ_AR))
    assert await tareas.procesar_reevaluaciones_vus(session, ints) == 0

    _fijar_reloj(monkeypatch, datetime(2025, 2, 28, 14, 15, 0, tzinfo=TZ_AR))
    assert await tareas.procesar_reevaluaciones_vus(session, ints) == 1


async def test_elegibilidad_explicita_positiva_no_evaluable_secundaria_y_prob_patogenica(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    ints: Integraciones,
    adaptadores: Adaptadores,
    demo: dict[RolUsuario, Usuario],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bio = demo[RolUsuario.BIOINFORMATICO]
    t0 = datetime(2026, 5, 10, 9, 0, tzinfo=TZ_AR)
    _fijar_reloj(monkeypatch, t0)

    # 1) Estudio con Fabry POSITIVO (con VUS incidental) y Pompe sin resolver por VUS.
    estudio = await _estudio_en_analisis(
        session,
        demo,
        genes=("GLA", "GAA"),
        codigos_patologia=("FABRY", "POMPE"),
        secundarios=("BRCA1",),
    )
    fabry_id = await _patologia_id(session, "FABRY")
    pompe_id = await _patologia_id(session, "POMPE")
    gla_pat = VARIANTES_CONOCIDAS["GLA"]
    gla_vus = await _variante_mock(adaptadores, "GLA", "vus")
    gaa_vus = await _variante_mock(adaptadores, "GAA", "vus")
    brca1_vus = await _variante_mock(adaptadores, "BRCA1", "vus")

    variantes = [
        {"gen": "GLA", "nomenclatura": gla_pat, "clasificacion": "PATOGENICA"},
        {"gen": "GLA", "nomenclatura": gla_vus, "clasificacion": "SIGNIFICADO_INCIERTO"},
        {"gen": "GAA", "nomenclatura": gaa_vus, "clasificacion": "SIGNIFICADO_INCIERTO"},
        {"gen": "BRCA1", "nomenclatura": brca1_vus, "clasificacion": "SIGNIFICADO_INCIERTO"},
    ]

    # Marcar la patología ya resuelta (POSITIVO) como sin resolver por VUS se rechaza.
    r_bad = await cliente.post(
        f"/bioinformatico/estudios/{estudio.id}/resultado",
        json={"variantes": variantes, "patologias_sin_resolver_por_vus": [fabry_id, pompe_id]},
        headers=headers(bio),
    )
    assert r_bad.status_code == 422 and r_bad.json()["code"] == "PATOLOGIA_NO_ELEGIBLE_VUS"

    # Marcar sólo Pompe califica únicamente Pompe.
    await ok(
        await cliente.post(
            f"/bioinformatico/estudios/{estudio.id}/resultado",
            json={"variantes": variantes, "patologias_sin_resolver_por_vus": [pompe_id]},
            headers=headers(bio),
        )
    )
    _fijar_reloj(monkeypatch, datetime(2027, 5, 10, 9, 0, tzinfo=TZ_AR))
    assert await tareas.procesar_reevaluaciones_vus(session, ints) == 1
    reanalisis = await session.scalar(
        select(Estudio).where(Estudio.estudio_origen_id == estudio.id, Estudio.tipo == TipoEstudio.REANALISIS)
    )
    assert reanalisis is not None
    assert await _genes_de(session, reanalisis.id) == {"GAA"}
    patologias_reanalisis = list(
        await session.scalars(
            select(EstudioPatologia.patologia_id).where(EstudioPatologia.estudio_id == reanalisis.id)
        )
    )
    assert patologias_reanalisis == [pompe_id]

    # 2) NEGATIVO con VUS sin marcar explícitamente NO programa reevaluación.
    sin_marca = await _estudio_en_analisis(session, demo, genes=("GAA",), codigos_patologia=("POMPE",))
    await ok(
        await cliente.post(
            f"/bioinformatico/estudios/{sin_marca.id}/resultado",
            json={
                "variantes": [
                    {"gen": "GAA", "nomenclatura": gaa_vus, "clasificacion": "SIGNIFICADO_INCIERTO"}
                ]
            },
            headers=headers(bio),
        )
    )
    assert (
        await session.scalar(select(ReevaluacionVus).where(ReevaluacionVus.estudio_origen_id == sin_marca.id))
        is None
    )

    # 3) NO_EVALUABLE (falta copias) no puede marcarse ni activa reevaluación.
    no_eval = await _estudio_en_analisis(session, demo, genes=("GAA",), codigos_patologia=("POMPE",))
    r_ne = await cliente.post(
        f"/bioinformatico/estudios/{no_eval.id}/resultado",
        json={
            "variantes": [
                {"gen": "GAA", "nomenclatura": VARIANTES_CONOCIDAS["GAA"], "clasificacion": "PATOGENICA"},
                {"gen": "GAA", "nomenclatura": gaa_vus, "clasificacion": "SIGNIFICADO_INCIERTO"},
            ],
            "patologias_sin_resolver_por_vus": [pompe_id],
        },
        headers=headers(bio),
    )
    assert r_ne.status_code == 422 and r_ne.json()["code"] == "PATOLOGIA_NO_ELEGIBLE_VUS"

    # 4) probablemente_patogenica en Apigen clasificada como BENIGNA por Bioinformático queda fuera.
    class CatalogoProbPat(BioinformaticaMock):
        async def variante_exacta(self, *, gen: str, nomenclatura: str) -> VarianteExterna | None:
            if gen == "GAA" and nomenclatura == "c.999A>T":
                return VarianteExterna("c.999A>T", "VAR-GAA-PP", "probablemente_patogenica")
            return await super().variante_exacta(gen=gen, nomenclatura=nomenclatura)

    adaptadores.bioinformatica = CatalogoProbPat()
    est_pp = await _estudio_en_analisis(session, demo, genes=("GAA",), codigos_patologia=("POMPE",))
    payload_pp = {
        "variantes": [{"gen": "GAA", "nomenclatura": "c.999A>T", "clasificacion": "BENIGNA"}],
        "patologias_sin_resolver_por_vus": [pompe_id],
    }
    conflicto = await cliente.post(
        f"/bioinformatico/estudios/{est_pp.id}/resultado", json=payload_pp, headers=headers(bio)
    )
    assert conflicto.status_code == 409
    r_pp = await cliente.post(
        f"/bioinformatico/estudios/{est_pp.id}/resultado",
        json={**payload_pp, "aceptar_discrepancias": conflicto.json()["huella"]},
        headers=headers(bio),
    )
    assert r_pp.status_code == 422 and r_pp.json()["code"] == "PATOLOGIA_NO_ELEGIBLE_VUS"


async def test_discrepancia_usa_clasificacion_bioinformatico_y_conserva_apigen(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    adaptadores: Adaptadores,
    demo: dict[RolUsuario, Usuario],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bio = demo[RolUsuario.BIOINFORMATICO]
    _fijar_reloj(monkeypatch, datetime(2026, 7, 1, 11, 0, tzinfo=TZ_AR))

    estudio = await _estudio_en_analisis(session, demo, genes=("GAA",), codigos_patologia=("POMPE",))
    pompe_id = await _patologia_id(session, "POMPE")
    gaa_benigna = await _variante_mock(adaptadores, "GAA", "benigna")

    cuerpo = {
        "variantes": [{"gen": "GAA", "nomenclatura": gaa_benigna, "clasificacion": "SIGNIFICADO_INCIERTO"}],
        "patologias_sin_resolver_por_vus": [pompe_id],
    }
    conflicto = await cliente.post(
        f"/bioinformatico/estudios/{estudio.id}/resultado", json=cuerpo, headers=headers(bio)
    )
    assert conflicto.status_code == 409
    confirmado = await ok(
        await cliente.post(
            f"/bioinformatico/estudios/{estudio.id}/resultado",
            json={**cuerpo, "aceptar_discrepancias": conflicto.json()["huella"]},
            headers=headers(bio),
        )
    )
    assert confirmado["variantes"][0]["clasificacion"] == "SIGNIFICADO_INCIERTO"
    assert confirmado["variantes"][0]["clasificacion_apigen"] == "benigna"
    assert confirmado["patologias"][0]["sin_resolver_por_vus"] is True
    assert (
        await session.scalar(select(ReevaluacionVus).where(ReevaluacionVus.estudio_origen_id == estudio.id))
        is not None
    )


async def test_conservacion_informe_original_un_solo_ciclo_y_flujo_e6(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    ints: Integraciones,
    adaptadores: Adaptadores,
    demo: dict[RolUsuario, Usuario],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bio = demo[RolUsuario.BIOINFORMATICO]
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    t0 = datetime(2026, 8, 20, 12, 0, tzinfo=TZ_AR)
    _fijar_reloj(monkeypatch, t0)

    estudio = await _estudio_en_analisis(session, demo, genes=("GAA",), codigos_patologia=("POMPE",))
    pompe_id = await _patologia_id(session, "POMPE")
    gaa_vus = await _variante_mock(adaptadores, "GAA", "vus")

    r_orig = await ok(
        await cliente.post(
            f"/bioinformatico/estudios/{estudio.id}/resultado",
            json={
                "variantes": [
                    {"gen": "GAA", "nomenclatura": gaa_vus, "clasificacion": "SIGNIFICADO_INCIERTO"}
                ],
                "patologias_sin_resolver_por_vus": [pompe_id],
            },
            headers=headers(bio),
        )
    )
    orig_row = await session.scalar(select(Resultado).where(Resultado.estudio_id == estudio.id))
    assert orig_row is not None
    orig_snapshot = (orig_row.id, orig_row.tipo, orig_row.detalle, orig_row.pdf_id)
    assert isinstance(adaptadores.storage, StorageMemoria)
    clave_pdf = r_orig["pdf_url"].removeprefix("memoria://").split("?")[0]
    pdf_original = await adaptadores.storage.leer(clave=clave_pdf)

    # Al año: el job crea la reevaluación, Bioinformática la toma (E27) y confirma (E28) con VUS persistente.
    t1 = datetime(2027, 8, 20, 12, 0, tzinfo=TZ_AR)
    _fijar_reloj(monkeypatch, t1)
    assert await tareas.procesar_reevaluaciones_vus(session, ints) == 1

    pendientes = await ok(await cliente.get("/bioinformatico/pendientes", headers=headers(bio)))
    assert len(pendientes) == 1
    re_id, re_ver = pendientes[0]["id"], pendientes[0]["version"]

    tomado = await ok(
        await cliente.post(
            f"/bioinformatico/estudios/{re_id}/tomar",
            json={"version": re_ver},
            headers=headers(bio),
        )
    )
    assert tomado["datos_crudos_url"] is not None

    await ok(
        await cliente.post(
            f"/bioinformatico/estudios/{re_id}/resultado",
            json={
                "variantes": [
                    {"gen": "GAA", "nomenclatura": gaa_vus, "clasificacion": "SIGNIFICADO_INCIERTO"}
                ],
                "patologias_sin_resolver_por_vus": [pompe_id],
            },
            headers=headers(bio),
        )
    )

    # Informe original intacto.
    await session.refresh(orig_row)
    assert (orig_row.id, orig_row.tipo, orig_row.detalle, orig_row.pdf_id) == orig_snapshot
    assert await adaptadores.storage.leer(clave=clave_pdf) == pdf_original

    # Un solo ciclo anual: la reevaluación VUS confirmada no reprograma otro ciclo automático.
    assert (
        await session.scalar(select(ReevaluacionVus).where(ReevaluacionVus.estudio_origen_id == re_id))
        is None
    )

    # Flujo E6 intacto: rechaza repetir GAA y permite pedir una patología con genes nuevos (MPS 1 / IDUA).
    r_repetido = await cliente.post(
        f"/medico/estudios/{estudio.id}/reanalisis",
        json={"genes_manuales": ["GAA"]},
        headers=headers(medico),
    )
    assert r_repetido.status_code == 422 and r_repetido.json()["code"] == "SIN_GENES_NUEVOS"

    mps1_id = await _patologia_id(session, "MPS1")
    r_nuevo = await cliente.post(
        f"/medico/estudios/{estudio.id}/reanalisis",
        json={"patologia_ids": [mps1_id]},
        headers=headers(medico),
    )
    assert r_nuevo.status_code == 201
    assert await _genes_de(session, r_nuevo.json()["id"]) == {"IDUA"}


async def test_patologia_que_vence_despues_entra_en_reevaluacion_posterior(
    session: AsyncSession,
    ints: Integraciones,
    demo: dict[RolUsuario, Usuario],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    estudio = await _estudio_en_analisis(
        session, demo, genes=("GAA", "GBA1"), codigos_patologia=("POMPE", "GAUCHER")
    )
    pompe_id = await _patologia_id(session, "POMPE")
    gaucher_id = await _patologia_id(session, "GAUCHER")

    t1 = datetime(2027, 6, 1, 10, 0, tzinfo=TZ_AR)
    t2 = t1 + timedelta(days=30)
    session.add_all(
        [
            ReevaluacionVus(
                estudio_origen_id=estudio.id,
                exoma_id=estudio.id,
                patologia_id=pompe_id,
                genes_evaluados=["GAA"],
                programada_para=t1.astimezone(UTC),
                estado=EstadoReevaluacionVus.PENDIENTE,
            ),
            ReevaluacionVus(
                estudio_origen_id=estudio.id,
                exoma_id=estudio.id,
                patologia_id=gaucher_id,
                genes_evaluados=["GBA1"],
                programada_para=t2.astimezone(UTC),
                estado=EstadoReevaluacionVus.PENDIENTE,
            ),
        ]
    )
    await session.flush()

    _fijar_reloj(monkeypatch, t1)
    assert await tareas.procesar_reevaluaciones_vus(session, ints) == 1
    assert (
        await session.scalar(
            select(func.count())
            .select_from(Estudio)
            .where(Estudio.estudio_origen_id == estudio.id, Estudio.tipo == TipoEstudio.REANALISIS)
        )
        == 1
    )

    _fijar_reloj(monkeypatch, t2)
    assert await tareas.procesar_reevaluaciones_vus(session, ints) == 1
    reanalisis = list(
        await session.scalars(
            select(Estudio)
            .where(Estudio.estudio_origen_id == estudio.id, Estudio.tipo == TipoEstudio.REANALISIS)
            .order_by(Estudio.id)
        )
    )
    assert len(reanalisis) == 2
    assert await _genes_de(session, reanalisis[0].id) == {"GAA"}
    assert await _genes_de(session, reanalisis[1].id) == {"GBA1"}
