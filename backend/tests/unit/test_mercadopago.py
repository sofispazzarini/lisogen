import json
from datetime import UTC, datetime

import pytest
import requests

from app.domain.errores import ErrorNegocio
from app.integrations import mercadopago as mp

ORDEN = {
    "id": "ORDTST123",
    "external_reference": "intento-123",
    "status": "created",
    "currency": "ARS",
    "total_amount": "750000.00",
    "checkout_url": "https://www.mercadopago.com.ar/checkout/v1/redirect?order_id=ORDTST123",
}


def _respuesta(status: int, datos: dict) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(datos).encode()
    return r


async def test_reutiliza_la_orden_si_mercadopago_ya_recibio_la_clave(monkeypatch) -> None:
    pedidos = []
    respuestas = iter(
        [
            _respuesta(409, {}),
            _respuesta(
                200, {"data": [{"id": ORDEN["id"], "external_reference": ORDEN["external_reference"]}]}
            ),
            _respuesta(200, ORDEN),
        ]
    )

    def request(metodo, url, **kw):
        pedidos.append((metodo, url, kw))
        return next(respuestas)

    monkeypatch.setattr(requests, "request", request)
    orden = await mp.MercadoPago("token-prueba").crear_orden(
        {"total_amount": "750000.00", "external_reference": "intento-123"},
        "intento-123",
        datetime.now(UTC),
    )
    assert orden.id == "ORDTST123"
    assert orden.status_detail is None
    assert pedidos[0][2]["headers"]["X-Idempotency-Key"] == "intento-123"
    assert pedidos[0][2]["data"] == '{"external_reference":"intento-123","total_amount":"750000.00"}'
    assert pedidos[1][2]["params"]["external_reference"] == "intento-123"
    assert pedidos[2][1].endswith("/ORDTST123")
    assert all(kw["allow_redirects"] is False for _, _, kw in pedidos)


async def test_rechaza_una_orden_fuera_de_prueba(monkeypatch) -> None:
    monkeypatch.setattr(requests, "request", lambda *a, **kw: _respuesta(201, {**ORDEN, "id": "ORD123"}))
    with pytest.raises(ErrorNegocio) as error:
        await mp.MercadoPago("token-prueba").crear_orden({}, "intento-123", datetime.now(UTC))
    assert error.value.code == "MERCADOPAGO_FUERA_DE_PRUEBA"


@pytest.mark.parametrize(
    ("status", "datos", "codigo"),
    [
        (400, {"errors": [{"code": "property_value"}]}, "MERCADOPAGO_CREACION_RECHAZADA"),
        (400, {"code": "required_properties"}, "MERCADOPAGO_CREACION_RECHAZADA"),
        (400, {"errors": [{"code": "idempotency_validation_failed"}]}, "MERCADOPAGO_NO_DISPONIBLE"),
        (400, {"errors": [{"code": "property_value"}, {"code": "otro"}]}, "MERCADOPAGO_NO_DISPONIBLE"),
        (400, {}, "MERCADOPAGO_NO_DISPONIBLE"),
        (500, {"errors": [{"code": "property_value"}]}, "MERCADOPAGO_NO_DISPONIBLE"),
    ],
)
async def test_clasifica_rechazos_de_creacion(monkeypatch, status, datos, codigo) -> None:
    monkeypatch.setattr(requests, "request", lambda *a, **kw: _respuesta(status, datos))
    with pytest.raises(ErrorNegocio) as error:
        await mp.MercadoPago("token-prueba").crear_orden({}, "intento-123", datetime.now(UTC))
    assert error.value.code == codigo


def test_checkout_debe_apuntar_a_la_orden_de_prueba() -> None:
    assert mp.checkout_valido(ORDEN["checkout_url"], "ORDTST123")
    assert not mp.checkout_valido(ORDEN["checkout_url"], "ORDTST456")
    assert not mp.checkout_valido("https://mercadopago.com.ar.ejemplo.com/?order_id=ORDTST123", "ORDTST123")
    recuperada = mp.OrdenMercadoPago.model_validate({**ORDEN, "checkout_url": None})
    assert mp.url_checkout(recuperada) == ORDEN["checkout_url"]


async def test_cancelar_consulta_el_estado_incluso_si_el_post_falla(monkeypatch) -> None:
    llamadas = []
    cancelada = {**ORDEN, "status": "canceled", "transactions": {"payments": [{}]}}
    respuestas = iter(
        [requests.Timeout(), _respuesta(200, cancelada), _respuesta(409, {}), _respuesta(200, cancelada)]
    )

    def request(metodo, url, **kw):
        llamadas.append((metodo, url, kw["headers"]))
        r = next(respuestas)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(requests, "request", request)
    cliente = mp.MercadoPago("token-prueba")
    orden = mp.OrdenMercadoPago.model_validate(ORDEN)
    for _ in range(2):
        resultado = await cliente.cancelar_orden(orden)
        assert resultado.orden.status == "canceled" and not resultado.rechazada
    assert [metodo for metodo, _, _ in llamadas] == ["POST", "GET", "POST", "GET"]
    assert llamadas[0][1].endswith("/ORDTST123/cancel")
    assert llamadas[0][2]["X-Idempotency-Key"] == llamadas[2][2]["X-Idempotency-Key"]


async def test_cancelar_reporta_el_rechazo_del_proveedor(monkeypatch) -> None:
    respuestas = iter([_respuesta(400, {"errors": [{"code": "maximum_items"}]}), _respuesta(200, ORDEN)])
    monkeypatch.setattr(requests, "request", lambda *a, **kw: next(respuestas))
    resultado = await mp.MercadoPago("token-prueba").cancelar_orden(mp.OrdenMercadoPago.model_validate(ORDEN))
    assert resultado.rechazada and resultado.orden.status == "created"
