"""E23 Consultar Orden del Día, E24 Recolectar Muestras, posición del Transportista y E19 Seguir Muestra."""

import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.domain.enums import EstadoEstudio, EstadoMuestra, EstadoParada
from app.domain.errores import Conflicto, ErrorNegocio, NoEncontrado
from app.domain.reglas import TZ_AR, es_dia_habil, volumen_suficiente
from app.integrations.ports import Parada, Punto
from app.integrations.registro import Integraciones
from app.models import (
    CentroExtraccion,
    Estudio,
    Lote,
    Muestra,
    OrdenDelDia,
    OrdenDelDiaParada,
    Paciente,
    PosicionTransportista,
    Provincia,
    Transportista,
    Turno,
    Usuario,
)
from app.models.logistica import GeneracionSinOrden
from app.schemas.comun import CentroSalida
from app.schemas.roles import DestinoSalida, MuestraSalida, OrdenDelDiaSalida, ParadaSalida, UbicacionMuestra
from app.services.comun import ahora, feriados
from app.services.muestras import registrar_cambio_estado
from app.services.transiciones import transicionar

COREA: Final = (Decimal("37.566500"), Decimal("126.978000"))  # Seúl: secuenciación del exoma
log = logging.getLogger(__name__)


def hoy() -> date:
    return ahora().astimezone(TZ_AR).date()


def lab_central() -> Punto:
    s = get_settings()
    return Punto(s.lab_central_lat, s.lab_central_lon)


async def _transportista(session: AsyncSession, usuario: Usuario) -> Transportista:
    t = await session.get(Transportista, usuario.id)
    if t is None:
        raise ErrorNegocio("TRANSPORTISTA_SIN_PROVINCIA", "Tu usuario no tiene una provincia asignada.", 403)
    return t


def _muestras_listas_en(centro_id: int):  # type: ignore[no-untyped-def]
    return (
        select(Muestra)
        .join(Turno, Turno.id == Muestra.turno_id)
        .where(Turno.centro_id == centro_id, Muestra.estado == EstadoMuestra.LISTO_PARA_RETIRAR)
    )


# --- Generación (la dispara el job de las 06:00, etapa 5) -------------------------------------


async def crear_orden(
    session: AsyncSession, ints: Integraciones, transportista: Transportista, fecha: date
) -> OrdenDelDia | None:
    """Orden del Día de un Transportista: Centros de su provincia con Muestras Listas para Retirar,
    en el orden que devuelve el módulo de optimización. No se regenera si ya existe (S8)."""
    # Serializa la consulta y la escritura con otro job o reintento del mismo transportista.
    await session.get(Transportista, transportista.usuario_id, with_for_update=True, populate_existing=True)
    existente = await session.scalar(
        select(OrdenDelDia).where(
            OrdenDelDia.transportista_id == transportista.usuario_id, OrdenDelDia.fecha == fecha
        )
    )
    if existente is not None:
        return None
    resultado = await session.get(
        GeneracionSinOrden, (transportista.usuario_id, fecha), populate_existing=True
    )
    if resultado is not None and not resultado.fallida:
        return None

    fallida = False
    try:
        async with session.begin_nested():
            orden = await _generar_recorrido(session, ints, transportista, fecha)
    except Exception:
        log.exception(
            "Falló la generación de la orden para transportista %s el %s", transportista.usuario_id, fecha
        )
        orden = None
        fallida = True

    if orden is not None:
        if resultado is not None:
            await session.delete(resultado)
    elif resultado is None:
        session.add(GeneracionSinOrden(
            transportista_id=transportista.usuario_id, fecha=fecha, fallida=fallida, actualizada_at=ahora()
        ))
    else:
        resultado.fallida, resultado.actualizada_at = fallida, ahora()
    return orden


async def _generar_recorrido(
    session: AsyncSession, ints: Integraciones, transportista: Transportista, fecha: date
) -> OrdenDelDia | None:
    centros = list(
        await session.scalars(
            select(CentroExtraccion)
            .where(
                CentroExtraccion.provincia_id == transportista.provincia_id,
                CentroExtraccion.id.in_(
                    select(Turno.centro_id)
                    .join(Muestra, Muestra.turno_id == Turno.id)
                    .where(Muestra.estado == EstadoMuestra.LISTO_PARA_RETIRAR)
                ),
            )
            .order_by(CentroExtraccion.id)
        )
    )
    if not centros:
        return None
    # El recorrido es abierto: empieza en uno de los Centros (el de menor id) y termina en el
    # Laboratorio Central (S29). La API deja fijos el primer y el último punto y ordena los del medio.
    lab = lab_central()
    paradas = [Parada(c.id, Punto(c.latitud, c.longitud)) for c in centros]
    inicio = min(paradas, key=lambda p: p.id)
    resto = [p for p in paradas if p.id != inicio.id]
    orden_ids = [
        inicio.id,
        *await ints.rutas.ordenar_paradas(origen=inicio.punto, paradas=resto, destino=lab),
    ]
    orden = OrdenDelDia(transportista_id=transportista.usuario_id, fecha=fecha)
    session.add(orden)
    await session.flush()
    session.add_all(
        OrdenDelDiaParada(orden_id=orden.id, centro_id=cid, posicion=pos)
        for pos, cid in enumerate(orden_ids, start=1)
    )
    await session.flush()
    return orden


async def generar_ordenes_del_dia(
    session: AsyncSession, ints: Integraciones, fecha: date
) -> list[OrdenDelDia]:
    """E23 ep. 1–2. Si el día es feriado o fin de semana no se genera Orden del Día (excepción)."""
    if not es_dia_habil(fecha, await feriados(session, fecha, fecha)):
        return []
    ordenes = []
    for t in await session.scalars(select(Transportista).order_by(Transportista.usuario_id)):
        orden = await crear_orden(session, ints, t, fecha)
        if orden is not None:
            ordenes.append(orden)
    return ordenes


# --- E23 Consultar Orden del Día --------------------------------------------------------------


async def orden_de(session: AsyncSession, usuario: Usuario, fecha: date) -> OrdenDelDia:
    await _transportista(session, usuario)
    # Misma lectura para la orden y el intento anterior, aunque termine un reintento a la vez.
    orden, resultado = (
        await session.execute(
            select(OrdenDelDia, GeneracionSinOrden)
            .select_from(Transportista)
            .outerjoin(
                OrdenDelDia,
                and_(OrdenDelDia.transportista_id == Transportista.usuario_id, OrdenDelDia.fecha == fecha),
            )
            .outerjoin(
                GeneracionSinOrden,
                and_(
                    GeneracionSinOrden.transportista_id == Transportista.usuario_id,
                    GeneracionSinOrden.fecha == fecha,
                ),
            )
            .where(Transportista.usuario_id == usuario.id)
        )
    ).one()
    if orden is not None:
        return orden
    if not es_dia_habil(fecha, await feriados(session, fecha, fecha)):
        raise ErrorNegocio(
            "ORDEN_DIA_NO_HABIL", "No se genera Orden del Día los fines de semana ni los feriados.", 404
        )
    if resultado is None:
        raise ErrorNegocio("ORDEN_PENDIENTE", "La Orden del Día todavía está pendiente de generación.", 404)
    if resultado.fallida:
        raise ErrorNegocio(
            "ORDEN_GENERACION_FALLIDA",
            "Falló la generación de la Orden del Día. Consultá con el Laboratorio.",
            404,
        )
    raise ErrorNegocio(
        "ORDEN_SIN_MUESTRAS", "Al generar la Orden del Día no había muestras listas en tu provincia.", 404
    )


async def orden_del_dia(
    session: AsyncSession, usuario: Usuario, fecha: date | None = None
) -> OrdenDelDiaSalida:
    fecha = fecha or hoy()
    t = await _transportista(session, usuario)
    orden = await orden_de(session, usuario, fecha)
    provincia = await session.get(Provincia, t.provincia_id)
    assert provincia is not None
    filas = await session.execute(
        select(OrdenDelDiaParada, CentroExtraccion)
        .join(CentroExtraccion, CentroExtraccion.id == OrdenDelDiaParada.centro_id)
        .where(OrdenDelDiaParada.orden_id == orden.id)
        .order_by(OrdenDelDiaParada.posicion)
    )
    paradas = []
    for parada, centro in filas:
        listas = 0
        if parada.estado == EstadoParada.PENDIENTE:
            listas = await session.scalar(
                select(func.count()).select_from(_muestras_listas_en(centro.id).subquery())
            ) or 0
        paradas.append(
            ParadaSalida(
                id=parada.id,
                posicion=parada.posicion,
                estado=parada.estado,
                centro=CentroSalida(
                    id=centro.id,
                    nombre=centro.nombre,
                    direccion=centro.direccion,
                    provincia=provincia.nombre,
                    latitud=centro.latitud,
                    longitud=centro.longitud,
                ),
                muestras_listas=int(listas),
                recogido_at=parada.recogido_at,
            )
        )
    en_camino = await session.scalar(
        select(func.count())
        .select_from(Muestra)
        .join(OrdenDelDiaParada, OrdenDelDiaParada.id == Muestra.parada_id)
        .where(OrdenDelDiaParada.orden_id == orden.id, Muestra.estado == EstadoMuestra.EN_CAMINO_LAB_CENTRAL)
    )
    lab = lab_central()
    return OrdenDelDiaSalida(
        id=orden.id,
        fecha=orden.fecha,
        provincia=provincia.nombre,
        paradas=paradas,
        destino=DestinoSalida(
            nombre="Laboratorio Central",
            direccion="Calle 62 N° 555, La Plata",
            latitud=lab.latitud,
            longitud=lab.longitud,
        ),
        muestras_en_camino=int(en_camino or 0),
        llegada_lab_at=orden.llegada_lab_at,
    )


# --- E24 Recolectar Muestras ------------------------------------------------------------------


async def registrar_posicion(
    session: AsyncSession, usuario: Usuario, latitud: Decimal, longitud: Decimal
) -> None:
    await _transportista(session, usuario)
    session.add(PosicionTransportista(transportista_id=usuario.id, latitud=latitud, longitud=longitud))


async def recolectar(
    session: AsyncSession, usuario: Usuario, parada_id: int, fecha: date | None = None
) -> int:
    """Marca el Centro como recogido y pasa sus Muestras a En camino al Laboratorio Central.
    El recorrido es fijo (S8): las paradas se recolectan en el orden de la Orden del Día."""
    orden = await orden_de(session, usuario, fecha or hoy())
    parada = await session.get(OrdenDelDiaParada, parada_id, with_for_update=True, populate_existing=True)
    if parada is None or parada.orden_id != orden.id:
        raise NoEncontrado("parada", "la")
    if parada.estado == EstadoParada.RECOGIDO:
        raise Conflicto("PARADA_RECOGIDA", "Ese Centro ya está marcado como recogido.")
    siguiente = await session.scalar(
        select(func.min(OrdenDelDiaParada.posicion)).where(
            OrdenDelDiaParada.orden_id == orden.id, OrdenDelDiaParada.estado == EstadoParada.PENDIENTE
        )
    )
    if parada.posicion != siguiente:
        raise Conflicto(
            "PARADA_FUERA_DE_ORDEN", "El recorrido es fijo: recolectá los Centros en el orden indicado."
        )
    momento = ahora()
    parada.estado, parada.recogido_at = EstadoParada.RECOGIDO, momento
    # Este SELECT fija qué muestras entran en el retiro. Una extracción que confirme
    # después queda LISTO_PARA_RETIRAR y se considera en la próxima orden.
    muestras = list(await session.scalars(
        _muestras_listas_en(parada.centro_id).order_by(Muestra.id).with_for_update(of=Muestra)
        .execution_options(populate_existing=True)
    ))
    for m in muestras:
        registrar_cambio_estado(
            session, m.id, m.estado, EstadoMuestra.EN_CAMINO_LAB_CENTRAL,
            usuario_id=usuario.id, momento=momento,
        )
        m.estado, m.parada_id, m.recolectada_at = EstadoMuestra.EN_CAMINO_LAB_CENTRAL, parada.id, momento
        estudio = await session.get(Estudio, m.estudio_id)
        assert estudio is not None
        await transicionar(
            session, estudio, EstadoEstudio.EN_CAMINO_LAB_CENTRAL, usuario, "Muestra recolectada"
        )
    centro = await session.get(CentroExtraccion, parada.centro_id)
    assert centro is not None
    session.add(
        PosicionTransportista(transportista_id=usuario.id, latitud=centro.latitud, longitud=centro.longitud)
    )
    return len(muestras)


# --- E19 Seguir Muestra en mapa ---------------------------------------------------------------


async def buscar_muestras(session: AsyncSession, texto: str) -> list[MuestraSalida]:
    """Búsqueda por Paciente (apellido, nombre o DNI) o por código de Estudio."""
    consulta = (
        select(Muestra, Estudio.codigo, Paciente, CentroExtraccion.nombre, Lote.codigo)
        .join(Estudio, Estudio.id == Muestra.estudio_id)
        .join(Paciente, Paciente.id == Estudio.paciente_id)
        .join(Turno, Turno.id == Muestra.turno_id)
        .join(CentroExtraccion, CentroExtraccion.id == Turno.centro_id)
        .outerjoin(Lote, Lote.id == Muestra.lote_id)
        .order_by(Muestra.tomada_at.desc())
        .limit(100)
    )
    texto = texto.strip()
    if texto:
        patron = f"%{texto}%"
        consulta = consulta.where(
            or_(
                Paciente.apellido.ilike(patron),
                Paciente.nombre.ilike(patron),
                Paciente.dni.ilike(patron),
                Estudio.codigo.ilike(patron),
            )
        )
    return [
        MuestraSalida(
            id=m.id,
            estudio_id=m.estudio_id,
            estudio_codigo=codigo,
            paciente=p.nombre_completo,
            nro_extraccion=m.nro_extraccion,
            volumen_ml=m.volumen_ml,
            volumen_bajo=not volumen_suficiente(m.volumen_ml),
            estado=m.estado,
            centro=centro,
            tomada_at=m.tomada_at,
            lote_codigo=lote,
        )
        for m, codigo, p, centro, lote in await session.execute(consulta)
    ]


async def ubicar_muestra(session: AsyncSession, muestra_id: int) -> UbicacionMuestra:
    """E19: dónde está la Muestra y qué Transportista la lleva."""
    muestra = await session.get(Muestra, muestra_id)
    if muestra is None:
        raise NoEncontrado("Muestra", "la")
    turno = await session.get(Turno, muestra.turno_id)
    assert turno is not None
    centro = await session.get(CentroExtraccion, turno.centro_id)
    assert centro is not None
    lab = lab_central()

    def salida(
        lat: Decimal, lon: Decimal, desc: str, transp: str | None = None, cuando: datetime | None = None
    ) -> UbicacionMuestra:
        return UbicacionMuestra(
            muestra_id=muestra.id,
            estado=muestra.estado,
            latitud=lat,
            longitud=lon,
            descripcion=desc,
            transportista=transp,
            actualizada_at=cuando,
        )

    match muestra.estado:
        case EstadoMuestra.LISTO_PARA_RETIRAR:
            return salida(
                centro.latitud,
                centro.longitud,
                f"Esperando al Transportista en {centro.nombre}",
                None,
                muestra.tomada_at,
            )
        case EstadoMuestra.EN_CAMINO_LAB_CENTRAL:
            parada = await session.get(OrdenDelDiaParada, muestra.parada_id)
            orden = await session.get(OrdenDelDia, parada.orden_id) if parada else None
            transportista = await session.get(Usuario, orden.transportista_id) if orden else None
            pos = (
                await session.scalar(
                    select(PosicionTransportista)
                    .where(PosicionTransportista.transportista_id == transportista.id)
                    .order_by(PosicionTransportista.registrada_at.desc(), PosicionTransportista.id.desc())
                    .limit(1)
                )
                if transportista
                else None
            )
            nombre = transportista.nombre_completo if transportista else None
            if pos is None:
                return salida(
                    centro.latitud,
                    centro.longitud,
                    "En camino al Laboratorio Central",
                    nombre,
                    muestra.recolectada_at,
                )
            return salida(
                pos.latitud, pos.longitud, "En camino al Laboratorio Central", nombre, pos.registrada_at
            )
        case EstadoMuestra.EN_VIAJE_COREA | EstadoMuestra.PROCESADA | EstadoMuestra.DESNATURALIZADA:
            return salida(COREA[0], COREA[1], "En Corea para la secuenciación", None, None)
        case _:
            return salida(
                lab.latitud, lab.longitud, "En el Laboratorio Central", None, muestra.llegada_lab_at
            )
