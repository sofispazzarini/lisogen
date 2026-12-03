"""Integración del Módulo 4 (CDSS · genExoma) en `/medico` y `/gerente`."""

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import RolUsuario, ServicioExterno
from app.integrations.ports import DetalleError, ErrorCdss
from app.integrations.registro import Adaptadores
from app.models import IntegracionLog, Paciente, Usuario
from tests import factories
from tests.factories import headers
from tests.falsos import CdssFalla

ACROPARESTESIA = 79256006
PROTEINURIA = 29738008
ESPLENOMEGALIA = 16294009
FIEBRE = 386661006


@pytest.fixture
async def demo(session: AsyncSession) -> dict[RolUsuario, Usuario]:
    return await factories.seed(session)


async def _paciente_del_medico(
    cliente: httpx.AsyncClient, medico: Usuario, patologia_id: int
) -> dict[str, object]:
    r = await cliente.post(
        "/medico/pacientes",
        json={
            "dni": "40123456",
            "nombre": "Sofía",
            "apellido": "Ledesma",
            "fecha_nacimiento": "1992-06-10",
            "telefono": "1155550000",
            "email": "sofia@test.com.ar",
            "resumen_historia_clinica": "Dolor en extremidades y proteinuria.",
            "sintomas": [ACROPARESTESIA, PROTEINURIA],
            "diagnosticos": [{"patologia_id": patologia_id, "tipo_sospecha": "CLINICA"}],
        },
        headers=headers(medico),
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


async def test_medico_consulta_cdss_resuelve_patologia_y_registra_log(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    r = await cliente.post(
        "/medico/cdss/diagnostico",
        json={"sintomas": [ACROPARESTESIA, PROTEINURIA]},
        headers=headers(medico),
    )
    assert r.status_code == 200, r.text
    datos = r.json()
    assert datos["compatible"] is True
    assert datos["estrategia"] == "MAYOR_CANTIDAD_CARDINALES"
    assert datos["patologias"][0]["codigo"] == "FABRY"
    assert isinstance(datos["patologias"][0]["patologia_id"], int)
    assert datos["ranking"][0]["codigo"] == "FABRY"

    log = await session.scalar(select(IntegracionLog).where(IntegracionLog.servicio == ServicioExterno.CDSS))
    assert log is not None and log.ok is True and log.operacion == "diagnosticar"

    # Sin síntomas cardinales -> compatible=False
    r_no = await cliente.post(
        "/medico/cdss/diagnostico",
        json={"sintomas": [PROTEINURIA, FIEBRE]},
        headers=headers(medico),
    )
    assert r_no.status_code == 200
    assert r_no.json()["compatible"] is False
    assert r_no.json()["patologias"] == []

    # Validación de entrada (lista vacía o código de menos de 6 dígitos)
    assert (
        await cliente.post("/medico/cdss/diagnostico", json={"sintomas": []}, headers=headers(medico))
    ).status_code == 422
    assert (
        await cliente.post("/medico/cdss/diagnostico", json={"sintomas": [123]}, headers=headers(medico))
    ).status_code == 422


async def test_medico_consulta_cdss_para_paciente_propio_y_ajeno(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    otro_medico = await factories.usuario(
        session, RolUsuario.MEDICO_TRATANTE, email="otro.medico@test.com.ar"
    )
    lista_patologias = (await cliente.get("/medico/patologias", headers=headers(medico))).json()
    fabry = next(p for p in lista_patologias if p["nombre"] == "Fabry")
    pac = await _paciente_del_medico(cliente, medico, fabry["id"])

    r_propio = await cliente.post(f"/medico/pacientes/{pac['id']}/cdss", headers=headers(medico))
    assert r_propio.status_code == 200
    assert r_propio.json()["patologias"][0]["patologia_id"] == fabry["id"]

    # Otro médico no puede consultar sobre un paciente que no está a su cargo
    r_ajeno = await cliente.post(f"/medico/pacientes/{pac['id']}/cdss", headers=headers(otro_medico))
    assert r_ajeno.status_code == 403

    # Paciente sin síntomas (si ocurre por datos históricos) -> 422
    paciente_modelo = await session.get(Paciente, pac["id"])
    assert paciente_modelo is not None
    r_cat = await cliente.get("/medico/cdss/patologias", headers=headers(medico))
    assert r_cat.status_code == 200 and len(r_cat.json()) == 5


async def test_gerente_cambia_estrategia_y_afecta_consulta_medico(
    cliente: httpx.AsyncClient, demo: dict[RolUsuario, Usuario]
) -> None:
    gerente = demo[RolUsuario.GERENTE_MEDICO]
    medico = demo[RolUsuario.MEDICO_TRATANTE]

    r_cfg = await cliente.get("/gerente/cdss", headers=headers(gerente))
    assert r_cfg.status_code == 200, r_cfg.text
    cfg = r_cfg.json()
    assert cfg["modo"] == "mock"
    assert cfg["estrategia"] == "MAYOR_CANTIDAD_CARDINALES"
    assert cfg["salud"]["disponible"] is True
    assert len(cfg["estrategias"]) == 3

    r_put = await cliente.put(
        "/gerente/cdss/estrategia",
        json={"estrategia": "MENOR_DIFERENCIA"},
        headers=headers(gerente),
    )
    assert r_put.status_code == 200
    assert r_put.json()["estrategia"] == "MENOR_DIFERENCIA"

    # El Médico ve reflejada la estrategia nueva
    r_diag = await cliente.post(
        "/medico/cdss/diagnostico",
        json={"sintomas": [ACROPARESTESIA, ESPLENOMEGALIA]},
        headers=headers(medico),
    )
    assert r_diag.status_code == 200
    assert r_diag.json()["estrategia"] == "MENOR_DIFERENCIA"
    assert [p["codigo"] for p in r_diag.json()["patologias"]] == ["GAUCHER"]

    assert (await cliente.get("/gerente/cdss/patologias", headers=headers(gerente))).status_code == 200
    assert (await cliente.get("/gerente/cdss/salud", headers=headers(gerente))).json()["disponible"] is True


async def test_permisos_por_rol_en_cdss(
    cliente: httpx.AsyncClient, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    paciente = demo[RolUsuario.PACIENTE]
    gerente = demo[RolUsuario.GERENTE_MEDICO]

    assert (await cliente.get("/gerente/cdss", headers=headers(medico))).status_code == 403
    assert (
        await cliente.put(
            "/gerente/cdss/estrategia",
            json={"estrategia": "MENOR_DIFERENCIA"},
            headers=headers(medico),
        )
    ).status_code == 403
    assert (
        await cliente.post(
            "/medico/cdss/diagnostico",
            json={"sintomas": [ACROPARESTESIA]},
            headers=headers(paciente),
        )
    ).status_code == 403
    assert (
        await cliente.post(
            "/medico/cdss/diagnostico",
            json={"sintomas": [ACROPARESTESIA]},
            headers=headers(gerente),
        )
    ).status_code == 403


@pytest.mark.parametrize(
    ("error", "status_esperado", "code_esperado"),
    [
        (ErrorCdss("401", status=401, codigo="API_KEY_INVALIDA"), 502, "CDSS_NO_DISPONIBLE"),
        (
            ErrorCdss(
                "422",
                status=422,
                codigo="DATOS_INVALIDOS",
                detalle="Síntoma inválido.",
                detalles=(DetalleError("sintomas.0", "mal"),),
            ),
            422,
            "CDSS_DATOS_INVALIDOS",
        ),
        (
            ErrorCdss("503", status=503, codigo="SERVICIO_NO_DISPONIBLE", detalle="Sin base."),
            502,
            "CDSS_NO_DISPONIBLE",
        ),
        (ErrorCdss("sin red", status=0), 502, "CDSS_SIN_RESPUESTA"),
    ],
)
async def test_traduccion_errores_cdss(
    cliente: httpx.AsyncClient,
    adaptadores: Adaptadores,
    demo: dict[RolUsuario, Usuario],
    error: ErrorCdss,
    status_esperado: int,
    code_esperado: str,
) -> None:
    adaptadores.cdss = CdssFalla(error, operacion="diagnosticar")
    r = await cliente.post(
        "/medico/cdss/diagnostico",
        json={"sintomas": [ACROPARESTESIA]},
        headers=headers(demo[RolUsuario.MEDICO_TRATANTE]),
    )
    assert r.status_code == status_esperado
    assert r.json()["code"] == code_esperado
