"""E8: reserva, apertura y conciliación de una orden de prueba de Mercado Pago."""

from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import uuid4

import jwt
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.domain.enums import EstadoEstudio
from app.domain.errores import Conflicto, ErrorNegocio
from app.integrations.dolarapi import CotizadorDolar
from app.integrations.mercadopago import (
    VENTANA_REENVIO_ORDEN,
    CreacionRechazada,
    MercadoPago,
    OrdenMercadoPago,
    url_checkout,
)
from app.models import Estudio, IntentoMercadoPago, Presupuesto, Usuario
from app.schemas.pagos import CotizacionMercadoPago, EstadoMercadoPago
from app.services.comun import ahora
from app.services.consultas import pago_vigente
from app.services.estudios import obtener_estudio
from app.services.finanzas import intento_mp_pendiente, presupuesto_de, registrar_pago

_cotizador = CotizadorDolar()
_ESPERA_REENVIO = timedelta(seconds=30)
_VIGENCIA_ORDEN = timedelta(days=1)


def cliente_mp(settings: Settings) -> MercadoPago:
    if not settings.mercadopago_access_token_prueba:
        raise ErrorNegocio("MERCADOPAGO_SIN_CONFIGURAR", "Faltan las credenciales de prueba.", 502)
    return MercadoPago(settings.mercadopago_access_token_prueba)


def _cotizacion_del_intento(intento: IntentoMercadoPago) -> CotizacionMercadoPago:
    return CotizacionMercadoPago.model_validate(
        {
            "monto_usd": intento.monto_usd,
            "monto_ars": intento.monto_ars,
            "ars_por_usd": intento.cotizacion,
            "fuente": intento.fuente_cotizacion,
            "fecha": intento.fecha_cotizacion,
        }
    )


async def estado(session: AsyncSession, estudio: Estudio) -> EstadoMercadoPago:
    p = await session.scalar(select(Presupuesto).where(Presupuesto.estudio_id == estudio.id))
    if p is None:
        return EstadoMercadoPago(estado="no_disponible")
    intento = await intento_mp_pendiente(session, p.id)
    if intento is not None:
        return EstadoMercadoPago(
            estado="pendiente",
            cotizacion=_cotizacion_del_intento(intento),
            checkout_url=intento.checkout_url,
            intento_referencia=intento.referencia,
            cancelacion_rechazada=intento.cancelacion_rechazada,
        )
    pago = await pago_vigente(session, p.id)
    if pago is not None:
        return EstadoMercadoPago(
            estado="acreditado" if pago.referencia_sim.startswith("MP-") else "no_disponible"
        )
    settings = get_settings()
    if (
        not settings.mercadopago_habilitado
        or estudio.estado != EstadoEstudio.POR_PAGAR
        or p.monto_a_pagar_usd <= 0
    ):
        return EstadoMercadoPago(estado="no_disponible")
    tasa = await _cotizador.cotizar(settings.mercadopago_ars_por_usd_fallback)
    monto_ars = (p.monto_a_pagar_usd * tasa.ars_por_usd).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if monto_ars <= 0:
        return EstadoMercadoPago(estado="no_disponible")
    cotizacion = CotizacionMercadoPago(
        monto_usd=p.monto_a_pagar_usd,
        monto_ars=monto_ars,
        ars_por_usd=tasa.ars_por_usd,
        fuente=tasa.fuente,
        fecha=tasa.fecha,
    )
    token = jwt.encode(
        {
            "typ": "cotizacion_mercadopago",
            "estudio_id": estudio.id,
            "cotizacion": cotizacion.model_dump(mode="json"),
            "exp": ahora() + timedelta(minutes=10),
        },
        settings.jwt_secret,
        algorithm="HS256",
    )
    return EstadoMercadoPago(estado="disponible", cotizacion=cotizacion, cotizacion_token=token)


def _leer_cotizacion(token: str | None, p: Presupuesto, settings: Settings) -> CotizacionMercadoPago:
    vencida = Conflicto("COTIZACION_VENCIDA", "Actualizá la cotización antes de abrir el pago.")
    try:
        datos = jwt.decode(
            token or "", settings.jwt_secret, algorithms=["HS256"], options={"require": ["exp"]}
        )
        cotizacion = CotizacionMercadoPago.model_validate(datos["cotizacion"])
    except (jwt.PyJWTError, ValidationError, KeyError) as exc:
        raise vencida from exc
    if (
        datos.get("typ") != "cotizacion_mercadopago"
        or datos.get("estudio_id") != p.estudio_id
        or cotizacion.monto_usd != p.monto_a_pagar_usd
    ):
        raise vencida
    return cotizacion


def _solicitud(estudio_id: int, referencia: str, monto_ars: Decimal, settings: Settings) -> dict[str, object]:
    base = (settings.mercadopago_retorno_web_url or settings.web_origin).rstrip("/")
    online: dict[str, object] = {"retries": {"allowed": False}}
    if base.startswith("https://"):
        retorno = f"{base}/paciente/estudios/{estudio_id}/pagar?mercadopago=1"
        online.update(success_url=retorno, failure_url=retorno, pending_url=retorno, auto_return="all")
    total = f"{monto_ars:.2f}"
    datos: dict[str, object] = {
        "type": "online",
        "processing_mode": "manual",
        "expiration_time": f"P{_VIGENCIA_ORDEN.days}D",
        "total_amount": total,
        "external_reference": referencia,
        "items": [{"title": "Presupuesto LisoGen (prueba)", "quantity": 1, "unit_price": total}],
        "config": {
            "online": online,
            "payment_method": {
                "max_installments": settings.mercadopago_max_cuotas,
                "not_allowed_ids": ["rapipago", "pagofacil"],
            },
        },
    }
    if settings.mercadopago_email_comprador_prueba:
        datos["payer"] = {"email": settings.mercadopago_email_comprador_prueba}
    return datos


async def iniciar(
    session: AsyncSession,
    estudio: Estudio,
    usuario: Usuario,
    token: str | None,
) -> EstadoMercadoPago:
    settings = get_settings()
    if not settings.mercadopago_habilitado:
        raise Conflicto("MERCADOPAGO_DESHABILITADO", "Mercado Pago está deshabilitado.")
    mp = cliente_mp(settings)
    await session.refresh(estudio, with_for_update=True)
    p = await presupuesto_de(session, estudio)
    if (
        estudio.estado != EstadoEstudio.POR_PAGAR
        or p.monto_a_pagar_usd <= 0
        or await pago_vigente(session, p.id) is not None
    ):
        raise Conflicto("ESTUDIO_NO_POR_PAGAR", "El Estudio no tiene un saldo pendiente para Mercado Pago.")
    intento = await intento_mp_pendiente(session, p.id)
    ahora_envio = ahora()
    if intento is None:
        cotizacion = _leer_cotizacion(token, p, settings)
        referencia = str(uuid4())
        intento = IntentoMercadoPago(
            referencia=referencia,
            presupuesto_id=p.id,
            solicitado_por=usuario.id,
            monto_usd=cotizacion.monto_usd,
            monto_ars=cotizacion.monto_ars,
            cotizacion=cotizacion.ars_por_usd,
            fuente_cotizacion=cotizacion.fuente,
            fecha_cotizacion=cotizacion.fecha,
            solicitud=_solicitud(estudio.id, referencia, cotizacion.monto_ars, settings),
        )
        session.add(intento)
    elif intento.orden_id is not None:
        return await estado(session, estudio)
    elif ahora_envio >= intento.creado_at + VENTANA_REENVIO_ORDEN:
        await session.commit()
        return await verificar(session, estudio)

    # La reserva se persiste antes del POST. Otro inicio puede consultar sin volver a enviar.
    primer_envio = intento.envio_reintentar_at is None
    limite = None
    if intento.envio_reintentar_at is None or intento.envio_reintentar_at <= ahora_envio:
        limite = ahora_envio + _ESPERA_REENVIO
        intento.envio_reintentar_at = limite
    await session.flush()
    referencia, solicitud = intento.referencia, intento.solicitud
    creado_at = intento.creado_at
    await session.commit()
    orden = None if primer_envio else await mp.buscar_orden(referencia, creado_at)
    if orden is None:
        if limite is None:
            return await estado(session, estudio)
        try:
            orden = await mp.crear_orden(solicitud, referencia, creado_at)
        except CreacionRechazada:
            orden = await mp.buscar_orden(referencia, creado_at)
            if orden is None:
                if primer_envio and await _cerrar_intento_sin_orden(session, estudio, referencia, limite):
                    await session.commit()
                raise
    if orden.external_reference != referencia:
        raise ErrorNegocio("ORDEN_INCONSISTENTE", "Mercado Pago devolvió otra referencia.", 502)
    if orden.status == "created" and not url_checkout(orden):
        raise ErrorNegocio("CHECKOUT_INVALIDO", "Mercado Pago no devolvió una URL de prueba válida.", 502)
    await conciliar(session, orden)
    return await estado(session, estudio)


def _coincide_monto(monto: str | None, esperado: Decimal) -> bool:
    try:
        return monto is not None and Decimal(monto) == esperado
    except InvalidOperation:
        return False


def _pago_completo(orden: OrdenMercadoPago, esperado: Decimal) -> bool:
    if _coincide_monto(orden.total_paid_amount, esperado):
        return True
    # Las cuotas con interés pueden tener un total mayor a cargo del comprador.
    transacciones = orden.transactions.payments if orden.transactions else None
    pagos = [pago for pago in transacciones or [] if pago.status not in {"failed", "canceled"}]
    if len(pagos) != 1:
        return False
    pago = pagos[0]
    cuotas = pago.payment_method.installments if pago.payment_method else None
    try:
        total = Decimal(orden.total_paid_amount or "0")
        return bool(
            cuotas
            and cuotas > 1
            and total.is_finite()
            and total > esperado
            and _coincide_monto(pago.amount, esperado)
            and _coincide_monto(pago.paid_amount, total)
            and (pago.status, pago.status_detail) == ("processed", "accredited")
        )
    except InvalidOperation:
        return False


async def conciliar(
    session: AsyncSession, orden: OrdenMercadoPago, *, cancelacion_rechazada: bool = False
) -> None:
    intento = await session.get(IntentoMercadoPago, orden.external_reference)
    if intento is None:
        return  # La aplicación puede tener otras órdenes de prueba.
    p = await session.get(Presupuesto, intento.presupuesto_id)
    assert p is not None
    estudio = await obtener_estudio(session, p.estudio_id, para_actualizar=True)
    await session.refresh(estudio)
    await session.refresh(p)
    await session.refresh(intento)
    if intento.estado != "pendiente":
        return
    _validar_orden_del_intento(orden, intento)
    if cancelacion_rechazada:
        intento.cancelacion_rechazada = True
    intento.orden_id = orden.id
    if url := url_checkout(orden):
        intento.checkout_url = url
    if orden.status in ("canceled", "failed", "refunded"):
        intento.estado = "cerrado"
    elif (orden.status, orden.status_detail) == ("processed", "accredited"):
        if (
            not _pago_completo(orden, intento.monto_ars)
            or intento.monto_usd != p.monto_a_pagar_usd
            or estudio.estado != EstadoEstudio.POR_PAGAR
        ):
            raise ErrorNegocio(
                "ORDEN_INCONSISTENTE", "El pago acreditado no coincide con el presupuesto.", 502
            )
        usuario = await session.get(Usuario, intento.solicitado_por)
        assert usuario is not None
        pago = await registrar_pago(
            session, usuario, estudio, p, f"MP-{orden.id}", f"Mercado Pago {orden.id}"
        )
        intento.pago_id = pago.id
        intento.estado = "acreditado"


def _validar_orden_del_intento(orden: OrdenMercadoPago, intento: IntentoMercadoPago) -> None:
    if (
        orden.external_reference != intento.referencia
        or intento.orden_id not in (None, orden.id)
        or orden.currency != "ARS"
        or not _coincide_monto(orden.total_amount, intento.monto_ars)
    ):
        raise ErrorNegocio(
            "ORDEN_INCONSISTENTE", "El importe o la referencia de Mercado Pago no coincide.", 502
        )


async def _intento_del_estudio(session: AsyncSession, estudio: Estudio) -> IntentoMercadoPago | None:
    p = await session.scalar(select(Presupuesto).where(Presupuesto.estudio_id == estudio.id))
    return await intento_mp_pendiente(session, p.id) if p is not None else None


async def _cerrar_intento_sin_orden(
    session: AsyncSession, estudio: Estudio, referencia: str, limite_envio: datetime | None
) -> bool:
    await session.refresh(estudio, with_for_update=True)
    pendiente = await session.get(IntentoMercadoPago, referencia, populate_existing=True)
    if (
        pendiente is None
        or pendiente.estado != "pendiente"
        or pendiente.orden_id is not None
        or pendiente.envio_reintentar_at != limite_envio
    ):
        return False
    pendiente.estado = "cerrado"
    return True


async def _consultar_intento(
    session: AsyncSession, estudio: Estudio, mp: MercadoPago, intento: IntentoMercadoPago
) -> OrdenMercadoPago | None:
    if intento.orden_id:
        return await mp.consultar_orden(intento.orden_id)
    referencia, creado_at, limite_envio = intento.referencia, intento.creado_at, intento.envio_reintentar_at
    fin_reenvio = creado_at + VENTANA_REENVIO_ORDEN
    # En los intentos que migró 0006, el límite inicial no identifica el último envío real.
    ultimo_envio_posible = fin_reenvio if limite_envio == creado_at else (limite_envio or creado_at)
    # Una búsqueda vacía sólo permite cerrar después de la vigencia del último envío posible.
    puede_cerrar = ahora() >= max(fin_reenvio, ultimo_envio_posible + _VIGENCIA_ORDEN)
    orden = await mp.buscar_orden(referencia, creado_at)
    if orden is None and puede_cerrar:
        await _cerrar_intento_sin_orden(session, estudio, referencia, limite_envio)
    return orden


async def verificar(session: AsyncSession, estudio: Estudio) -> EstadoMercadoPago:
    intento = await _intento_del_estudio(session, estudio)
    if intento is not None:
        orden = await _consultar_intento(session, estudio, cliente_mp(get_settings()), intento)
        if orden is not None:
            _validar_orden_del_intento(orden, intento)
            await conciliar(session, orden)
    return await estado(session, estudio)


async def cancelar(session: AsyncSession, estudio: Estudio, referencia: str) -> EstadoMercadoPago:
    intento = await _intento_del_estudio(session, estudio)
    # Una solicitud repetida o de una pestaña antigua nunca cancela un intento nuevo.
    if intento is None or intento.referencia != referencia:
        return await estado(session, estudio)
    mp = cliente_mp(get_settings())
    orden = await _consultar_intento(session, estudio, mp, intento)
    if orden is not None:
        _validar_orden_del_intento(orden, intento)
        rechazada = False
        if orden.status in ("created", "action_required") and not intento.cancelacion_rechazada:
            resultado = await mp.cancelar_orden(orden)
            orden, rechazada = resultado.orden, resultado.rechazada
            _validar_orden_del_intento(orden, intento)
        await conciliar(session, orden, cancelacion_rechazada=rechazada)
    return await estado(session, estudio)
