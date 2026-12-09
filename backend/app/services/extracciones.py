"""Tomar Muestra: el Centro de Extracción informa la Muestra tomada en el Turno.

S46: el Extraccionista no es un rol del sistema; el Centro avisa por `POST /integraciones/extraccion/...`
(clave compartida en `.env`). Un aviso repetido no crea otra Muestra, y un aviso que llega después del cierre
de jornada corrige la inasistencia. El seed y los tests de punta a punta usan `registrar_extraccion`."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import EstadoEstudio, EstadoTurno
from app.domain.errores import Conflicto, ErrorNegocio, NoEncontrado
from app.models import Estudio, Muestra, Turno
from app.services.comun import ahora
from app.services.muestras import registrar_cambio_estado
from app.services.transiciones import transicionar

HABILITANTES = (EstadoEstudio.PAGADO, EstadoEstudio.AUTORIZADO)


async def _corregir_inasistencia(session: AsyncSession, turno: Turno, estudio: Estudio) -> None:
    """S46: el aviso llegó después del cierre de jornada, que ya había marcado AUSENTE. Se descuenta esa
    inasistencia. Sólo si el Estudio sigue esperando Turno (PAGADO/AUTORIZADO) y sin otro Turno reservado:
    si el Paciente ya sacó uno nuevo o fue la quinta inasistencia (pago perdido), lo resuelve una persona."""
    reservado = await session.scalar(
        select(Turno.id).where(Turno.estudio_id == estudio.id, Turno.estado == EstadoTurno.RESERVADO)
    )
    if reservado is not None:
        raise Conflicto(
            "TURNO_NUEVO_RESERVADO",
            "El Paciente ya tiene un Turno nuevo reservado: cancelalo antes de registrar esta extracción.",
        )
    if estudio.estado not in HABILITANTES:
        raise Conflicto(
            "INASISTENCIA_NO_REVERTIBLE",
            "El Turno figura como ausente y el Estudio ya cambió de estado (p. ej. se perdió el pago por "
            "5 inasistencias). Avisá al Administrativo para corregirlo.",
        )
    estudio.inasistencias = max(0, estudio.inasistencias - 1)


async def registrar_extraccion(session: AsyncSession, turno_id: int, volumen_ml: Decimal) -> Muestra:
    """Turno RESERVADO (o AUSENTE por aviso tardío) → REALIZADO; nueva Muestra LISTO_PARA_RETIRAR; Estudio →
    Listo para Retirar."""
    if volumen_ml <= 0:
        raise ErrorNegocio("VOLUMEN_INVALIDO", "El volumen de la Muestra tiene que ser mayor a cero.")
    turno = await session.get(Turno, turno_id, with_for_update=True)
    if turno is None:
        raise NoEncontrado("Turno")
    if turno.estado not in (EstadoTurno.RESERVADO, EstadoTurno.AUSENTE):
        raise Conflicto("TURNO_NO_RESERVADO", "El Turno no está reservado.")
    estudio = await session.get(Estudio, turno.estudio_id, with_for_update=True)
    assert estudio is not None
    if turno.estado == EstadoTurno.AUSENTE:
        await _corregir_inasistencia(session, turno, estudio)
    previas = int(await session.scalar(select(func.count()).where(Muestra.estudio_id == estudio.id)) or 0)
    turno.estado = EstadoTurno.REALIZADO
    muestra = Muestra(
        estudio_id=estudio.id, turno_id=turno.id, nro_extraccion=previas + 1, volumen_ml=volumen_ml
    )
    session.add(muestra)
    await session.flush()
    # Alta de la Muestra en su historial (estado anterior nulo; la hace el sistema, no una persona)
    registrar_cambio_estado(session, muestra.id, None, muestra.estado, usuario_id=None, momento=ahora())
    await transicionar(
        session,
        estudio,
        EstadoEstudio.LISTO_PARA_RETIRAR,
        None,
        f"Muestra tomada (extracción {muestra.nro_extraccion}, {volumen_ml} ml)",
    )
    return muestra


async def informar_extraccion(
    session: AsyncSession, turno_id: int, volumen_ml: Decimal, centro_id: int | None = None
) -> tuple[Muestra, bool]:
    """Aviso del Centro. Devuelve (Muestra, creada): si el Turno ya tiene Muestra, es un reenvío del mismo
    aviso y se devuelve la existente sin tocar nada (S46)."""
    turno = await session.get(Turno, turno_id, with_for_update=True)
    if turno is None or (centro_id is not None and turno.centro_id != centro_id):
        raise NoEncontrado("Turno")
    previa = await session.scalar(select(Muestra).where(Muestra.turno_id == turno_id))
    if previa is not None:
        return previa, False
    return await registrar_extraccion(session, turno_id, volumen_ml), True
