"""Ficha del Paciente: fecha y Médico de alta, e historial de cambios de la ficha y sus familiares (D7)."""

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import RolUsuario
from app.models import ProfesionalMedico, Usuario
from tests import factories
from tests.factories import headers


@pytest.fixture
async def demo(session: AsyncSession) -> dict[RolUsuario, Usuario]:
    return await factories.seed(session)


async def test_la_ficha_informa_fecha_y_medico_de_alta(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    paciente = await factories.paciente(session, medico)
    r = await cliente.get(f"/medico/pacientes/{paciente.id}", headers=headers(medico))
    assert r.status_code == 200, r.text
    ficha = r.json()
    profesional = await session.get(ProfesionalMedico, medico.id)
    assert profesional is not None
    assert ficha["medico_alta"] == {"nombre": medico.nombre_completo, "matricula": profesional.matricula}
    assert ficha["fecha_alta"].startswith(str(paciente.created_at.year))
    assert ficha["historial"] == []  # el alta no es un cambio: se informa arriba


async def test_cambios_de_familiares_y_de_familia_quedan_en_el_historial(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    h = headers(medico)
    paciente = await factories.paciente(session, medico)
    otra_familia = await factories.paciente(session, medico)
    anterior = paciente.familia_codigo

    r = await cliente.post(
        f"/medico/pacientes/{paciente.id}/familiograma",
        json={
            "familiares": [
                {"parentesco": "MADRE", "nombre": "Marta", "apellido": "Rivas"},
                {"parentesco": "TIA", "nombre": "Ana", "apellido": "Rivas", "lado": "MATERNO"},
            ]
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    r = await cliente.post(
        f"/medico/pacientes/{paciente.id}/familiograma", json={"familiares": []}, headers=h
    )
    assert r.status_code == 200, r.text
    r = await cliente.put(
        f"/medico/pacientes/{paciente.id}/familia",
        json={"familia_codigo": otra_familia.familia_codigo},
        headers=h,
    )
    assert r.status_code == 200, r.text

    historial = (await cliente.get(f"/medico/pacientes/{paciente.id}", headers=h)).json()["historial"]
    assert [c["accion"] for c in historial] == [  # el más reciente primero
        "FAMILIA_VINCULADA",
        "FAMILIOGRAMA_REGENERADO",
        "FAMILIARES_AGREGADOS",
    ]
    assert {c["autor"] for c in historial} == {medico.nombre_completo}
    assert historial[0]["detalle"] == f"De {anterior} a {otra_familia.familia_codigo}"
    assert historial[1]["detalle"] is None
    assert historial[2]["detalle"] == "Madre Marta, Tía Ana"


async def test_vincular_a_la_misma_familia_no_deja_rastro(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    h = headers(medico)
    paciente = await factories.paciente(session, medico)
    r = await cliente.put(
        f"/medico/pacientes/{paciente.id}/familia",
        json={"familia_codigo": paciente.familia_codigo},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert (await cliente.get(f"/medico/pacientes/{paciente.id}", headers=h)).json()["historial"] == []


async def test_quitar_un_familiar_queda_en_el_historial(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    """S47: el Médico quita un familiar cargado por error; se registra y el Familiograma se regenera."""
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    h = headers(medico)
    paciente = await factories.paciente(session, medico)
    r = await cliente.post(
        f"/medico/pacientes/{paciente.id}/familiograma",
        json={
            "familiares": [
                {"parentesco": "MADRE", "nombre": "Marta", "apellido": "Rivas"},
                {"parentesco": "HERMANO", "nombre": "Luis", "apellido": "Rivas"},
            ]
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    ficha = (await cliente.get(f"/medico/pacientes/{paciente.id}", headers=h)).json()
    luis = next(f for f in ficha["familiares"] if f["nombre"] == "Luis")

    r = await cliente.delete(f"/medico/pacientes/{paciente.id}/familiares/{luis['id']}", headers=h)
    assert r.status_code == 200, r.text
    ficha = (await cliente.get(f"/medico/pacientes/{paciente.id}", headers=h)).json()
    assert [f["nombre"] for f in ficha["familiares"]] == ["Marta"]
    assert ficha["familiograma_url"] is not None
    assert ficha["historial"][0]["accion"] == "FAMILIAR_ELIMINADO"
    assert ficha["historial"][0]["detalle"] == "Hermano Luis"

    r = await cliente.delete(f"/medico/pacientes/{paciente.id}/familiares/{luis['id']}", headers=h)
    assert r.status_code == 404

    marta = ficha["familiares"][0]
    r = await cliente.delete(f"/medico/pacientes/{paciente.id}/familiares/{marta['id']}", headers=h)
    assert r.status_code == 200, r.text
    ficha = (await cliente.get(f"/medico/pacientes/{paciente.id}", headers=h)).json()
    assert ficha["familiares"] == [] and ficha["familiograma_url"] is None
