"""Cliente del entorno de prueba de Checkout Pro vía Orders."""

import asyncio
import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import NAMESPACE_URL, uuid5

import requests
from pydantic import BaseModel, ValidationError

from app.domain.errores import ErrorNegocio

URL_ORDERS = "https://api.mercadopago.com/v1/orders"
VENTANA_REENVIO_ORDEN = timedelta(hours=24)
ORDEN_DE_PRUEBA = re.compile(r"ORDTST[A-Z0-9]{1,58}")
_ERRORES_VALIDACION_CREACION = frozenset(
    {
        "invalid_total_amount",
        "json_syntax_error",
        "maximum_items",
        "minimum_properties",
        "order_items_total_amount_mismatch",
        "property_type",
        "property_value",
        "required_properties",
        "unsupported_properties",
    }
)


class MedioDePago(BaseModel):
    installments: int | None = None


class PagoDeOrden(BaseModel):
    amount: str | None = None
    paid_amount: str | None = None
    status: str | None = None
    status_detail: str | None = None
    payment_method: MedioDePago | None = None


class TransaccionesDeOrden(BaseModel):
    payments: list[PagoDeOrden] | None = None


class ReferenciaOrden(BaseModel):
    id: str
    external_reference: str


class OrdenMercadoPago(ReferenciaOrden):
    status: str
    status_detail: str | None = None
    currency: str
    total_amount: str
    total_paid_amount: str | None = None
    checkout_url: str | None = None
    transactions: TransaccionesDeOrden | None = None


class OrdenesEncontradas(BaseModel):
    data: list[ReferenciaOrden]


class ConflictoOrden(Exception):
    """Hay que consultar el estado de la orden antes de resolver el conflicto."""


class CancelacionRechazada(Exception):
    """El proveedor rechazó la solicitud de cancelación."""


class CreacionRechazada(ErrorNegocio):
    def __init__(self) -> None:
        super().__init__(
            "MERCADOPAGO_CREACION_RECHAZADA",
            "Mercado Pago rechazó la creación de la orden.",
            502,
        )


def _rechazo_de_validacion(respuesta: requests.Response) -> bool:
    try:
        datos = respuesta.json()
    except ValueError:
        return False
    if not isinstance(datos, dict):
        return False
    errores = datos.get("errors", [])
    if not isinstance(errores, list) or any(not isinstance(error, dict) for error in errores):
        return False
    codigos = [error.get("code") for error in errores]
    codigos.extend(datos[campo] for campo in ("code", "error") if campo in datos)
    return bool(codigos) and all(
        isinstance(codigo, str) and codigo in _ERRORES_VALIDACION_CREACION for codigo in codigos
    )


@dataclass(frozen=True)
class ResultadoCancelacion:
    orden: OrdenMercadoPago
    rechazada: bool = False


def es_orden_de_prueba(orden_id: str) -> bool:
    return ORDEN_DE_PRUEBA.fullmatch(orden_id) is not None


def checkout_valido(url: str | None, orden_id: str) -> bool:
    if not url:
        return False
    try:
        partes = urlsplit(url)
    except ValueError:
        return False
    host = partes.hostname or ""
    return (
        partes.scheme == "https"
        and (host == "mercadopago.com.ar" or host.endswith(".mercadopago.com.ar"))
        and partes.username is None
        and partes.password is None
        and parse_qs(partes.query).get("order_id") == [orden_id]
    )


def url_checkout(orden: OrdenMercadoPago) -> str | None:
    if checkout_valido(orden.checkout_url, orden.id):
        return orden.checkout_url
    if (
        orden.checkout_url is None
        and orden.status == "created"
        and orden.currency == "ARS"
        and es_orden_de_prueba(orden.id)
    ):
        # La consulta de una orden recuperada puede omitir la URL que devolvió el POST.
        return f"https://www.mercadopago.com.ar/checkout/v1/redirect?order_id={orden.id}"
    return None


def firma_valida(*, secreto: str, firma: str, request_id: str, orden_id: str) -> bool:
    if not secreto or not request_id or not orden_id:
        return False
    campos = dict(seccion.strip().split("=", 1) for seccion in firma.split(",") if "=" in seccion)
    ts, enviada = campos.get("ts", ""), campos.get("v1", "")
    if not ts.isascii() or not ts.isdigit() or not re.fullmatch(r"[0-9a-f]{64}", enviada):
        return False
    manifiesto = f"id:{orden_id.lower()};request-id:{request_id};ts:{ts};"
    esperada = hmac.new(secreto.encode(), manifiesto.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(enviada, esperada)


class MercadoPago:
    def __init__(self, token: str) -> None:
        self._token = token

    def _pedido(
        self,
        metodo: str,
        url: str,
        datos: dict[str, object] | None = None,
        clave: str | None = None,
        *,
        params: dict[str, str] | None = None,
    ) -> bytes:
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        if clave:
            headers["X-Idempotency-Key"] = clave
        if datos is not None:
            headers["Content-Type"] = "application/json"
        try:
            respuesta = requests.request(
                metodo,
                url,
                headers=headers,
                data=json.dumps(datos, sort_keys=True, separators=(",", ":")) if datos is not None else None,
                params=params,
                timeout=6,
                allow_redirects=False,
            )
            if metodo == "POST" and url.endswith("/cancel") and respuesta.status_code == 400:
                raise CancelacionRechazada()
            if (
                metodo == "POST"
                and url == URL_ORDERS
                and respuesta.status_code == 400
                and _rechazo_de_validacion(respuesta)
            ):
                raise CreacionRechazada()
            if metodo == "POST" and respuesta.status_code == 409:
                raise ConflictoOrden()
            if respuesta.status_code not in (200, 201):
                raise requests.HTTPError()
        except requests.RequestException as exc:
            raise ErrorNegocio(
                "MERCADOPAGO_NO_DISPONIBLE", "No pudimos verificar la orden de Mercado Pago. Reintentá.", 502
            ) from exc
        return respuesta.content

    @staticmethod
    def _orden(contenido: bytes) -> OrdenMercadoPago:
        try:
            orden = OrdenMercadoPago.model_validate_json(contenido)
        except ValidationError as exc:
            raise ErrorNegocio(
                "ORDEN_INCONSISTENTE", "Mercado Pago devolvió una orden inválida.", 502
            ) from exc
        if not es_orden_de_prueba(orden.id):
            raise ErrorNegocio(
                "MERCADOPAGO_FUERA_DE_PRUEBA", "Verificá las credenciales de prueba de Mercado Pago.", 502
            )
        return orden

    async def crear_orden(
        self, datos: dict[str, object], clave: str, creado_at: datetime
    ) -> OrdenMercadoPago:
        if datetime.now(UTC) < creado_at + VENTANA_REENVIO_ORDEN:
            try:
                contenido = await asyncio.to_thread(self._pedido, "POST", URL_ORDERS, datos, clave)
                return self._orden(contenido)
            except ConflictoOrden:
                pass
            except ErrorNegocio as exc:
                if exc.code != "ORDEN_INCONSISTENTE":
                    raise
        orden = await self.buscar_orden(clave, creado_at)
        if orden is None:
            raise ErrorNegocio("ORDEN_NO_ENCONTRADA", "Todavía no pudimos recuperar la orden.", 502)
        return orden

    async def buscar_orden(self, referencia: str, creado_at: datetime) -> OrdenMercadoPago | None:
        inicio = creado_at.astimezone(UTC) - timedelta(minutes=1)
        fin = min(datetime.now(UTC), inicio + timedelta(days=30))
        contenido = await asyncio.to_thread(
            self._pedido,
            "GET",
            URL_ORDERS,
            params={
                "begin_date": inicio.isoformat(),
                "end_date": fin.isoformat(),
                "external_reference": referencia,
                "limit": "2",
            },
        )
        error = ErrorNegocio("ORDEN_INCONSISTENTE", "No pudimos recuperar la orden de Mercado Pago.", 502)
        try:
            ordenes = OrdenesEncontradas.model_validate_json(contenido).data
        except ValidationError as exc:
            raise error from exc
        if not ordenes:
            return None
        if len(ordenes) != 1 or ordenes[0].external_reference != referencia:
            raise error
        return await self.consultar_orden(ordenes[0].id)

    async def consultar_orden(self, orden_id: str) -> OrdenMercadoPago:
        if not es_orden_de_prueba(orden_id):
            raise ErrorNegocio("ORDEN_INVALIDA", "La orden de prueba no es válida.")
        contenido = await asyncio.to_thread(self._pedido, "GET", f"{URL_ORDERS}/{orden_id}")
        orden = self._orden(contenido)
        if orden.id != orden_id:
            raise ErrorNegocio("ORDEN_INCONSISTENTE", "Mercado Pago devolvió otra orden.", 502)
        return orden

    async def cancelar_orden(self, orden: OrdenMercadoPago) -> ResultadoCancelacion:
        if not es_orden_de_prueba(orden.id):
            raise ErrorNegocio("ORDEN_INVALIDA", "La orden de prueba no es válida.")
        url = f"{URL_ORDERS}/{orden.id}/cancel"
        clave = str(uuid5(NAMESPACE_URL, url))
        rechazada = False
        try:
            await asyncio.to_thread(self._pedido, "POST", url, clave=clave)
        except CancelacionRechazada:
            rechazada = True
        except (ConflictoOrden, ErrorNegocio):
            # La orden pudo cancelarse o acreditarse aunque el POST haya fallado.
            pass
        try:
            actual = await self.consultar_orden(orden.id)
        except ErrorNegocio:
            if not rechazada:
                raise
            # Hubo un rechazo explícito y el último estado conocido sigue abierto.
            actual = orden
        return ResultadoCancelacion(actual, rechazada)
