"""S43 Compartir la historia clínica: el Paciente le da permiso de lectura a otro Médico hasta revocarlo."""

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import CanalNotif, RolUsuario
from app.models import AuditoriaAcceso, Notificacion, Paciente, Usuario
from tests import factories
from tests.factories import headers
from tests.flujos import ok


async def _paciente_con_cuenta(session: AsyncSession, medico: Usuario) -> tuple[Paciente, Usuario]:
    p = await factories.paciente(session, medico)
    cuenta = await session.get(Usuario, p.usuario_id)
    assert cuenta is not None
    return p, cuenta


async def test_el_paciente_comparte_y_revoca_su_historia(
    cliente: httpx.AsyncClient, session: AsyncSession
) -> None:
    de_alta = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    otro = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    p, cuenta = await _paciente_con_cuenta(session, de_alta)

    # La lista ofrece a los demás Médicos, no al que ya lo atiende
    medicos = await ok(await cliente.get("/paciente/medicos", headers=headers(cuenta)))
    ids = {m["id"] for m in medicos}
    assert otro.id in ids and de_alta.id not in ids
    assert all(m["matricula"] and "especialidades" in m for m in medicos)

    r = await cliente.post("/paciente/accesos", json={"medico_id": otro.id}, headers=headers(cuenta))
    assert r.status_code == 201
    acceso = r.json()
    assert acceso["medico_id"] == otro.id and acceso["matricula"]

    # Ya no aparece en la lista para elegir, y sí en los permisos vigentes
    ids = {m["id"] for m in await ok(await cliente.get("/paciente/medicos", headers=headers(cuenta)))}
    assert otro.id not in ids
    assert [a["id"] for a in await ok(await cliente.get("/paciente/accesos", headers=headers(cuenta)))] == [
        acceso["id"]
    ]

    # El Médico recibe un aviso (APP + MAIL) sin el nombre del Paciente
    avisos = list(await session.scalars(select(Notificacion).where(Notificacion.usuario_id == otro.id)))
    assert {a.canal for a in avisos} == {CanalNotif.APP, CanalNotif.MAIL}
    assert all(p.apellido not in a.cuerpo and p.apellido not in a.asunto for a in avisos)

    # Ve el resumen y los síntomas, sin datos de contacto, y la lectura queda auditada
    lista = await ok(await cliente.get("/medico/historias-compartidas", headers=headers(otro)))
    assert [h["paciente_id"] for h in lista] == [p.id]
    historia = await ok(await cliente.get(f"/medico/historias-compartidas/{p.id}", headers=headers(otro)))
    assert historia["resumen_historia_clinica"] == "Resumen de prueba."
    assert historia["sintomas"] == []
    assert not {"dni", "telefono", "email_contacto", "estudios"} & set(historia)
    auditoria = await session.scalar(
        select(AuditoriaAcceso).where(AuditoriaAcceso.accion == "VER_HISTORIA_COMPARTIDA")
    )
    assert auditoria is not None and auditoria.usuario_id == otro.id and auditoria.entidad_id == p.id

    # El permiso no abre el resto de la ficha ni los Estudios
    assert (await cliente.get(f"/medico/pacientes/{p.id}", headers=headers(otro))).status_code == 403

    # El Paciente lo revoca y el Médico pierde el acceso
    await ok(await cliente.delete(f"/paciente/accesos/{acceso['id']}", headers=headers(cuenta)))
    assert await ok(await cliente.get("/paciente/accesos", headers=headers(cuenta))) == []
    assert await ok(await cliente.get("/medico/historias-compartidas", headers=headers(otro))) == []
    r = await cliente.get(f"/medico/historias-compartidas/{p.id}", headers=headers(otro))
    assert r.status_code == 403 and r.json()["code"] == "SIN_PERMISO"
    ids = {m["id"] for m in await ok(await cliente.get("/paciente/medicos", headers=headers(cuenta)))}
    assert otro.id in ids  # se le puede volver a dar acceso


async def test_se_puede_volver_a_dar_acceso_despues_de_revocar(
    cliente: httpx.AsyncClient, session: AsyncSession
) -> None:
    de_alta = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    otro = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    _, cuenta = await _paciente_con_cuenta(session, de_alta)
    primero = await ok(
        await cliente.post("/paciente/accesos", json={"medico_id": otro.id}, headers=headers(cuenta)), 201
    )
    await ok(await cliente.delete(f"/paciente/accesos/{primero['id']}", headers=headers(cuenta)))
    segundo = await ok(
        await cliente.post("/paciente/accesos", json={"medico_id": otro.id}, headers=headers(cuenta)), 201
    )
    assert segundo["id"] != primero["id"]
    assert len(await ok(await cliente.get("/paciente/accesos", headers=headers(cuenta)))) == 1


async def test_no_se_da_acceso_dos_veces_ni_a_quien_ya_lo_atiende(
    cliente: httpx.AsyncClient, session: AsyncSession
) -> None:
    de_alta = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    otro = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    _, cuenta = await _paciente_con_cuenta(session, de_alta)

    await ok(
        await cliente.post("/paciente/accesos", json={"medico_id": otro.id}, headers=headers(cuenta)), 201
    )
    r = await cliente.post("/paciente/accesos", json={"medico_id": otro.id}, headers=headers(cuenta))
    assert r.status_code == 409 and r.json()["code"] == "ACCESO_YA_OTORGADO"

    r = await cliente.post("/paciente/accesos", json={"medico_id": de_alta.id}, headers=headers(cuenta))
    assert r.status_code == 409 and r.json()["code"] == "MEDICO_YA_TIENE_ACCESO"


async def test_solo_se_da_acceso_a_medicos_tratantes(
    cliente: httpx.AsyncClient, session: AsyncSession
) -> None:
    de_alta = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    admin = await factories.usuario(session, RolUsuario.ADMINISTRATIVO)
    _, cuenta = await _paciente_con_cuenta(session, de_alta)
    for medico_id in (admin.id, 999_999_999):
        r = await cliente.post("/paciente/accesos", json={"medico_id": medico_id}, headers=headers(cuenta))
        assert r.status_code == 404 and r.json()["code"] == "MEDICO_NO_ENCONTRADO"


async def test_busqueda_de_medicos_por_nombre_o_matricula(
    cliente: httpx.AsyncClient, session: AsyncSession
) -> None:
    de_alta = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    buscado = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    buscado.apellido = "Zubiría-Prueba"
    await session.flush()
    _, cuenta = await _paciente_con_cuenta(session, de_alta)

    r = await ok(await cliente.get("/paciente/medicos", params={"q": "zubiría-pr"}, headers=headers(cuenta)))
    assert [m["id"] for m in r] == [buscado.id]
    r = await ok(
        await cliente.get("/paciente/medicos", params={"q": "no-existe-xyz"}, headers=headers(cuenta))
    )
    assert r == []


async def test_un_paciente_no_toca_los_accesos_de_otro(
    cliente: httpx.AsyncClient, session: AsyncSession
) -> None:
    de_alta = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    otro = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    _, cuenta = await _paciente_con_cuenta(session, de_alta)
    _, ajena = await _paciente_con_cuenta(session, de_alta)
    acceso = await ok(
        await cliente.post("/paciente/accesos", json={"medico_id": otro.id}, headers=headers(cuenta)), 201
    )

    assert await ok(await cliente.get("/paciente/accesos", headers=headers(ajena))) == []
    r = await cliente.delete(f"/paciente/accesos/{acceso['id']}", headers=headers(ajena))
    assert r.status_code == 404 and r.json()["code"] == "ACCESO_NO_ENCONTRADO"
    assert len(await ok(await cliente.get("/paciente/accesos", headers=headers(cuenta)))) == 1


async def test_un_medico_sin_permiso_no_ve_la_historia(
    cliente: httpx.AsyncClient, session: AsyncSession
) -> None:
    de_alta = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    extrano = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    p, _ = await _paciente_con_cuenta(session, de_alta)
    r = await cliente.get(f"/medico/historias-compartidas/{p.id}", headers=headers(extrano))
    assert r.status_code == 403 and r.json()["code"] == "SIN_PERMISO"
    assert await ok(await cliente.get("/medico/historias-compartidas", headers=headers(extrano))) == []


async def test_los_accesos_son_por_rol(cliente: httpx.AsyncClient, session: AsyncSession) -> None:
    medico = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    _, cuenta = await _paciente_con_cuenta(session, medico)
    assert (await cliente.get("/paciente/accesos", headers=headers(medico))).status_code == 403
    assert (await cliente.get("/medico/historias-compartidas", headers=headers(cuenta))).status_code == 403
    assert (await cliente.get("/paciente/accesos")).status_code == 401
