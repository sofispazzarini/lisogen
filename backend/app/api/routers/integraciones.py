"""Webhooks de servicios externos con autenticación por cada proveedor."""

from typing import Annotated

from fastapi import APIRouter, Header, Query

from app.api.deps import Sesion
from app.config import get_settings
from app.domain.errores import ErrorNegocio
from app.integrations.mercadopago import es_orden_de_prueba, firma_valida
from app.schemas.comun import Error, Ok
from app.services import lotes, pagos_mercadopago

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
