"""Tomar Muestra: el Centro de Extracción avisa por `/integraciones/extraccion/turnos/{id}` (S46)."""

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.domain.enums import EstadoEstudio, EstadoMuestra, EstadoTurno, RolUsuario
from app.integrations.registro import Adaptadores, Integraciones
from app.jobs import tareas
from app.models import Muestra, Paciente, Usuario
from app.models.logistica import MuestraEstadoHistorial
from tests import factories, flujos
from tests.integration.test_jobs import _con_turno, _vencer

CLAVE = "clave-del-centro-de-prueba"


@pytest.fixture
async def demo(session: AsyncSession) -> dict[RolUsuario, Usuario]:
    return await factories.seed(session)


@pytest.fixture
def ints(session: AsyncSession, adaptadores: Adaptadores) -> Integraciones:
    return Integraciones(session, adaptadores)


@pytest.fixture(autouse=True)
def clave_del_centro(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "extraccion_api_key", CLAVE)


def _url(turno_id: int) -> str:
    return f"/integraciones/extraccion/turnos/{turno_id}"


async def _muestras(session: AsyncSession, estudio_id: int) -> int:
    return int(await session.scalar(select(func.count()).where(Muestra.estudio_id == estudio_id)) or 0)


async def test_el_centro_informa_la_muestra_y_el_estudio_queda_listo_para_retirar(
    cliente: httpx.AsyncClient, session: AsyncSession, ints: Integraciones, demo: dict[RolUsuario, Usuario]
) -> None:
    estudio, turno = await _con_turno(session, ints, demo)
    r = await cliente.post(_url(turno.id), json={"volumen_ml": "5.00"}, headers={"X-API-Key": CLAVE})
    assert r.status_code == 200, r.text
    assert r.json()["creada"] is True and r.json()["nro_extraccion"] == 1
    await session.refresh(turno)
    await session.refresh(estudio)
    assert turno.estado == EstadoTurno.REALIZADO
    assert estudio.estado == EstadoEstudio.LISTO_PARA_RETIRAR
    # El alta de la Muestra queda en su historial: estado anterior nulo y sin usuario (lo hace el sistema).
    filas = list(
        await session.scalars(
            select(MuestraEstadoHistorial).where(MuestraEstadoHistorial.muestra_id == r.json()["muestra_id"])
        )
    )
    assert [(f.estado_anterior, f.estado_nuevo, f.usuario_id) for f in filas] == [
        (None, EstadoMuestra.LISTO_PARA_RETIRAR, None)
    ]


async def test_aviso_repetido_no_crea_otra_muestra(
    cliente: httpx.AsyncClient, session: AsyncSession, ints: Integraciones, demo: dict[RolUsuario, Usuario]
) -> None:
    estudio, turno = await _con_turno(session, ints, demo)
    primera = await cliente.post(_url(turno.id), json={"volumen_ml": "5"}, headers={"X-API-Key": CLAVE})
    segunda = await cliente.post(_url(turno.id), json={"volumen_ml": "5"}, headers={"X-API-Key": CLAVE})
    assert segunda.status_code == 200 and segunda.json()["creada"] is False
    assert segunda.json()["muestra_id"] == primera.json()["muestra_id"]
    assert await _muestras(session, estudio.id) == 1
    historial = await session.scalar(
        select(func.count()).where(MuestraEstadoHistorial.muestra_id == primera.json()["muestra_id"])
    )
    assert historial == 1  # el reenvío no agrega otro alta


@pytest.mark.parametrize("clave", [None, "otra-clave"])
async def test_sin_la_clave_del_centro_se_rechaza(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    ints: Integraciones,
    demo: dict[RolUsuario, Usuario],
    clave: str | None,
) -> None:
    estudio, turno = await _con_turno(session, ints, demo)
    cabeceras = {"X-API-Key": clave} if clave else {}
    r = await cliente.post(_url(turno.id), json={"volumen_ml": "5"}, headers=cabeceras)
    assert r.status_code == 401 and r.json()["code"] == "CLAVE_CENTRO_INVALIDA"
    assert await _muestras(session, estudio.id) == 0


async def test_sin_clave_configurada_el_endpoint_queda_cerrado(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    ints: Integraciones,
    demo: dict[RolUsuario, Usuario],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "extraccion_api_key", "")
    _, turno = await _con_turno(session, ints, demo)
    r = await cliente.post(_url(turno.id), json={"volumen_ml": "5"}, headers={"X-API-Key": ""})
    assert r.status_code == 401


async def test_turno_de_otro_centro_o_inexistente_no_se_encuentra(
    cliente: httpx.AsyncClient, session: AsyncSession, ints: Integraciones, demo: dict[RolUsuario, Usuario]
) -> None:
    _, turno = await _con_turno(session, ints, demo)
    otro = await cliente.post(
        _url(turno.id),
        json={"volumen_ml": "5", "centro_id": turno.centro_id + 999},
        headers={"X-API-Key": CLAVE},
    )
    assert otro.status_code == 404
    assert (
        await cliente.post(_url(0), json={"volumen_ml": "5"}, headers={"X-API-Key": CLAVE})
    ).status_code == 404


@pytest.mark.parametrize("volumen", ["0", "-1", "100"])
async def test_volumen_invalido(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    ints: Integraciones,
    demo: dict[RolUsuario, Usuario],
    volumen: str,
) -> None:
    _, turno = await _con_turno(session, ints, demo)
    r = await cliente.post(_url(turno.id), json={"volumen_ml": volumen}, headers={"X-API-Key": CLAVE})
    assert r.status_code == 422


async def test_aviso_tardio_corrige_la_inasistencia(
    cliente: httpx.AsyncClient, session: AsyncSession, ints: Integraciones, demo: dict[RolUsuario, Usuario]
) -> None:
    """El cierre de jornada ya marcó AUSENTE; después llega el aviso del Centro."""
    estudio, turno = await _con_turno(session, ints, demo)
    await _vencer(session, turno)
    assert await tareas.cierre_de_jornada(session, ints) == 1
    await session.refresh(turno)
    await session.refresh(estudio)
    assert turno.estado == EstadoTurno.AUSENTE and estudio.inasistencias == 1

    r = await cliente.post(_url(turno.id), json={"volumen_ml": "4"}, headers={"X-API-Key": CLAVE})
    assert r.status_code == 200, r.text
    await session.refresh(turno)
    await session.refresh(estudio)
    assert turno.estado == EstadoTurno.REALIZADO
    assert estudio.estado == EstadoEstudio.LISTO_PARA_RETIRAR and estudio.inasistencias == 0
    assert await _muestras(session, estudio.id) == 1


async def test_aviso_tardio_no_se_aplica_si_hay_un_turno_nuevo(
    cliente: httpx.AsyncClient, session: AsyncSession, ints: Integraciones, demo: dict[RolUsuario, Usuario]
) -> None:
    """Si el Paciente ya sacó otro Turno, la corrección la resuelve una persona (no se pisa nada)."""
    estudio, turno = await _con_turno(session, ints, demo)
    await _vencer(session, turno)
    await tareas.cierre_de_jornada(session, ints)
    dia = await flujos.proximo_dia_habil(session)
    paciente = await session.get(Paciente, estudio.paciente_id)
    assert paciente is not None
    cuenta = await session.get(Usuario, paciente.usuario_id)
    assert cuenta is not None
    nuevo = await flujos.sacar_turno(cliente, cuenta, estudio.id, turno.centro_id, flujos.slot(dia, 12))
    assert nuevo["id"] != turno.id
    r = await cliente.post(_url(turno.id), json={"volumen_ml": "4"}, headers={"X-API-Key": CLAVE})
    assert r.status_code == 409 and r.json()["code"] == "TURNO_NUEVO_RESERVADO"
    assert await _muestras(session, estudio.id) == 0
