"""Webhooks de servicios externos con autenticación por cada proveedor."""

import hmac
from typing import Annotated

from fastapi import APIRouter, Header, Query

from app.api.deps import Sesion
from app.config import get_settings
from app.domain.errores import ErrorNegocio
from app.integrations.mercadopago import es_orden_de_prueba, firma_valida
from app.schemas.comun import Error, ExtraccionEntrada, ExtraccionSalida, Ok
from app.services import extracciones, lotes, pagos_mercadopago

router = APIRouter(prefix="/integraciones", tags=["integraciones"], responses={404: {"model": Error}})


@router.post(
    "/fedex/lotes/{lote_id}/{token}", response_model=Ok, summary="FedEx confirma el retiro del Lote (E20)"
)
async def fedex_confirma_retiro(lote_id: int, token: str, session: Sesion) -> Ok:
    await lotes.confirmar_retiro_fedex(session, lote_id, token)
    return Ok()


@router.post(
    "/mercadopago/orders",
    response_model=Ok,
    summary="Notificación orders_v2 de Mercado Pago (prueba)",
    responses={401: {"model": Error}, 502: {"model": Error}},
)
async def mercadopago_orders(
    session: Sesion,
    orden_id: Annotated[str, Query(alias="data.id", max_length=64)] = "",
    x_signature: Annotated[str, Header()] = "",
    x_request_id: Annotated[str, Header()] = "",
) -> Ok:
    settings = get_settings()
    if not firma_valida(
        secreto=settings.mercadopago_webhook_secret,
        firma=x_signature,
        request_id=x_request_id,
        orden_id=orden_id,
    ):
        raise ErrorNegocio("FIRMA_WEBHOOK_INVALIDA", "La firma de Mercado Pago no es válida.", 401)
    orden_id = orden_id.upper()
    if es_orden_de_prueba(orden_id):
        orden = await pagos_mercadopago.cliente_mp(settings).consultar_orden(orden_id)
        await pagos_mercadopago.conciliar(session, orden)
    return Ok()


@router.post(
    "/extraccion/turnos/{turno_id}",
    response_model=ExtraccionSalida,
    summary="El Centro de Extracción informa la Muestra tomada (Tomar Muestra)",
    responses={401: {"model": Error}, 409: {"model": Error}},
)
async def centro_informa_extraccion(
    turno_id: int,
    datos: ExtraccionEntrada,
    session: Sesion,
    x_api_key: Annotated[str, Header()] = "",
) -> ExtraccionSalida:
    clave = get_settings().extraccion_api_key
    if not clave or not hmac.compare_digest(x_api_key.encode(), clave.encode()):
        raise ErrorNegocio("CLAVE_CENTRO_INVALIDA", "La clave del Centro de Extracción no es válida.", 401)
    muestra, creada = await extracciones.informar_extraccion(
        session, turno_id, datos.volumen_ml, datos.centro_id
    )
    return ExtraccionSalida(
        muestra_id=muestra.id, nro_extraccion=muestra.nro_extraccion, estado_turno="REALIZADO", creada=creada
    )
