import hashlib
import hmac
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.domain.enums import EstadoEstudio, RolUsuario
from app.domain.errores import ErrorNegocio
from app.integrations.dolarapi import Cotizacion
from app.integrations.mercadopago import (
    CreacionRechazada,
    OrdenMercadoPago,
    ResultadoCancelacion,
    TransaccionesDeOrden,
)
from app.models import IntentoMercadoPago, MovimientoFinanciero, Paciente, Pago
from app.services import pagos_mercadopago
from app.services.comun import ahora
from tests import factories, flujos
from tests.factories import headers
from tests.flujos import ok

ORDEN_ID = "ORDTST123"
CHECKOUT = f"https://www.mercadopago.com.ar/checkout/v1/redirect?order_id={ORDEN_ID}"
SECRET = "secreto-webhook-prueba"


class MercadoPagoFalso:
    def __init__(self) -> None:
        self.pedidos: list[tuple[dict, str]] = []
        self.orden: OrdenMercadoPago | None = None
        self.falla = False
        self.falla_antes_de_crear: ErrorNegocio | None = None
        self.cancelaciones = 0
        self.acreditar_al_cancelar = False
        self.rechazar_cancelacion = False

    async def crear_orden(self, datos, clave, creado_at) -> OrdenMercadoPago:
        self.pedidos.append((datos, clave))
        if self.falla_antes_de_crear is not None:
            raise self.falla_antes_de_crear
        orden_id = ORDEN_ID
        if self.orden is not None:
            orden_id = self.orden.id if self.orden.external_reference == clave else "ORDTST456"
        self.orden = OrdenMercadoPago(
            id=orden_id,
            external_reference=clave,
            status="created",
            currency="ARS",
            total_amount=datos["total_amount"],
            checkout_url=CHECKOUT.replace(ORDEN_ID, orden_id),
        )
        if self.falla:
            raise ErrorNegocio("MERCADOPAGO_NO_DISPONIBLE", "Tiempo de espera agotado.", 502)
        return self.orden

    async def consultar_orden(self, orden_id: str) -> OrdenMercadoPago:
        assert self.orden is not None and self.orden.id == orden_id
        return self.orden

    async def buscar_orden(self, referencia, creado_at) -> OrdenMercadoPago | None:
        return self.orden if self.orden and self.orden.external_reference == referencia else None

    async def cancelar_orden(self, orden: OrdenMercadoPago) -> ResultadoCancelacion:
        self.cancelaciones += 1
        if self.rechazar_cancelacion:
            return ResultadoCancelacion(orden, rechazada=True)
        if self.acreditar_al_cancelar:
            orden.status = "processed"
            orden.status_detail = "accredited"
            orden.total_paid_amount = orden.total_amount
        else:
            orden.status = "canceled"
        return ResultadoCancelacion(orden)


@pytest.fixture
def mp(monkeypatch) -> MercadoPagoFalso:
    settings = get_settings()
    monkeypatch.setattr(settings, "mercadopago_habilitado", True)
    monkeypatch.setattr(settings, "mercadopago_webhook_secret", SECRET)
    falso = MercadoPagoFalso()
    monkeypatch.setattr(pagos_mercadopago, "cliente_mp", lambda _: falso)

    async def cotizar(respaldo):
        return Cotizacion(Decimal("1500.00"), "respaldo", None)

    monkeypatch.setattr(pagos_mercadopago._cotizador, "cotizar", cotizar)
    return falso


@pytest.fixture
async def presupuesto(cliente: httpx.AsyncClient, session: AsyncSession):
    usuarios = await factories.seed(session)
    paciente = await session.scalar(select(Paciente).where(Paciente.dni == "30111222"))
    assert paciente is not None
    estudio = await flujos.alta_estudio(cliente, session, usuarios[RolUsuario.MEDICO_TRATANTE], paciente.id)
    await flujos.emitir_presupuesto(cliente, usuarios[RolUsuario.ADMINISTRATIVO], estudio["id"])
    return estudio["id"], usuarios[RolUsuario.PACIENTE]


def _headers_mp() -> dict[str, str]:
    manifiesto = f"id:{ORDEN_ID.lower()};request-id:prueba;ts:1742505638683;"
    firma = hmac.new(SECRET.encode(), manifiesto.encode(), hashlib.sha256).hexdigest()
    return {"x-request-id": "prueba", "x-signature": f"ts=1742505638683,v1={firma}"}


async def test_timeout_doble_inicio_y_webhook_duplicado(cliente, session, presupuesto, mp) -> None:
    estudio_id, paciente = presupuesto
    h = headers(paciente)
    base = f"/paciente/estudios/{estudio_id}"
    cotizacion = await ok(await cliente.get(f"{base}/mercadopago", headers=h))
    assert Decimal(cotizacion["cotizacion"]["monto_ars"]) == Decimal("750000.00")
    datos = {"cotizacion_token": cotizacion["cotizacion_token"]}

    mp.falla = True
    assert (await cliente.post(f"{base}/mercadopago", json=datos, headers=h)).status_code == 502
    assert await session.scalar(select(func.count()).select_from(IntentoMercadoPago)) == 1
    rechazado = await cliente.post(f"{base}/pagar", headers=h)
    assert rechazado.status_code == 409 and rechazado.json()["code"] == "MERCADOPAGO_PENDIENTE"
    cupon = await cliente.post(f"{base}/cupon", data={"codigo": "CUPON"}, headers=h)
    assert cupon.status_code == 409 and cupon.json()["code"] == "MERCADOPAGO_PENDIENTE"
    assert await session.scalar(select(func.count()).select_from(Pago)) == 0
    assert (await ok(await cliente.get(base, headers=h)))["estado"] == EstadoEstudio.POR_PAGAR

    mp.falla = False
    for _ in range(2):
        r = await ok(await cliente.post(f"{base}/mercadopago", json=datos, headers=h))
        assert r["estado"] == "pendiente" and r["checkout_url"] == CHECKOUT
    assert len(mp.pedidos) == 1  # La respuesta se perdió, pero la orden original ya estaba creada.
    medios_de_pago = mp.pedidos[0][0]["config"]["payment_method"]
    assert medios_de_pago["max_installments"] == 3
    assert medios_de_pago["not_allowed_ids"] == ["rapipago", "pagofacil"]

    url = f"/integraciones/mercadopago/orders?data.id={ORDEN_ID}"
    assert (await cliente.post(url)).status_code == 401
    assert mp.orden is not None
    mp.orden.status = "processed"
    mp.orden.total_paid_amount = "750000.00"
    assert (await cliente.post(url, headers=_headers_mp())).status_code == 200
    assert await session.scalar(select(func.count()).select_from(Pago)) == 0
    mp.orden.status_detail = "accredited"
    mp.orden.total_paid_amount = "1.00"
    assert (await cliente.post(url, headers=_headers_mp())).status_code == 502
    assert await session.scalar(select(func.count()).select_from(Pago)) == 0
    mp.orden.total_paid_amount = "750000.00"
    for _ in range(2):
        assert (await cliente.post(url, headers=_headers_mp())).status_code == 200
    assert await session.scalar(select(func.count()).select_from(Pago)) == 1
    assert await session.scalar(select(func.count()).select_from(MovimientoFinanciero)) == 1
    assert (await ok(await cliente.get(base, headers=h)))["estado"] == EstadoEstudio.PAGADO


async def test_orden_rechazada_reabre_pago_simulado(cliente, presupuesto, mp) -> None:
    estudio_id, paciente = presupuesto
    h = headers(paciente)
    url = f"/paciente/estudios/{estudio_id}/mercadopago"
    cotizacion = await ok(await cliente.get(url, headers=h))
    await ok(await cliente.post(url, json={"cotizacion_token": cotizacion["cotizacion_token"]}, headers=h))
    assert mp.orden is not None
    mp.orden.status = "processing"
    mp.orden.status_detail = "in_process"
    pendiente = await ok(await cliente.post(f"{url}/verificar", headers=h))
    assert pendiente["estado"] == "pendiente"
    mp.orden.status = "failed"
    mp.orden.status_detail = "processing_error"
    cerrada = await ok(await cliente.post(f"{url}/verificar", headers=h))
    assert cerrada["estado"] == "disponible"
    pago = await flujos.pagar(cliente, paciente, estudio_id)
    assert pago["referencia"].startswith("SIM-")


async def test_rechazo_de_creacion_sin_orden_libera_el_presupuesto(cliente, session, presupuesto, mp):
    estudio_id, paciente = presupuesto
    h = headers(paciente)
    url = f"/paciente/estudios/{estudio_id}/mercadopago"
    cotizacion = await ok(await cliente.get(url, headers=h))
    mp.falla_antes_de_crear = CreacionRechazada()

    respuesta = await cliente.post(url, json={"cotizacion_token": cotizacion["cotizacion_token"]}, headers=h)
    assert respuesta.status_code == 502 and respuesta.json()["code"] == "MERCADOPAGO_CREACION_RECHAZADA"
    assert (await ok(await cliente.get(url, headers=h)))["estado"] == "disponible"
    assert await session.scalar(select(IntentoMercadoPago.estado)) == "cerrado"
    assert await session.scalar(select(func.count()).select_from(Pago)) == 0
    assert (await flujos.pagar(cliente, paciente, estudio_id))["referencia"].startswith("SIM-")


async def test_timeout_sin_orden_conserva_reserva_aunque_se_rechace_un_reenvio(
    cliente, session, presupuesto, mp
) -> None:
    estudio_id, paciente = presupuesto
    h = headers(paciente)
    base = f"/paciente/estudios/{estudio_id}"
    url = f"{base}/mercadopago"
    cotizacion = await ok(await cliente.get(url, headers=h))
    datos = {"cotizacion_token": cotizacion["cotizacion_token"]}

    mp.falla_antes_de_crear = ErrorNegocio("MERCADOPAGO_NO_DISPONIBLE", "Tiempo de espera agotado.", 502)
    assert (await cliente.post(url, json=datos, headers=h)).status_code == 502
    pendiente = await ok(await cliente.post(url, json=datos, headers=h))
    assert pendiente["estado"] == "pendiente" and pendiente["checkout_url"] is None
    assert len(mp.pedidos) == 1

    intento = await session.get(IntentoMercadoPago, pendiente["intento_referencia"])
    assert intento is not None
    intento.envio_reintentar_at = ahora() - timedelta(seconds=1)
    await session.commit()
    mp.falla_antes_de_crear = CreacionRechazada()
    assert (await cliente.post(url, json=datos, headers=h)).status_code == 502
    assert len(mp.pedidos) == 2 and mp.pedidos[0] == mp.pedidos[1]
    assert (await ok(await cliente.get(url, headers=h)))["estado"] == "pendiente"
    bloqueado = await cliente.post(f"{base}/pagar", headers=h)
    assert bloqueado.status_code == 409 and bloqueado.json()["code"] == "MERCADOPAGO_PENDIENTE"
    assert await session.scalar(select(func.count()).select_from(Pago)) == 0


@pytest.fixture
async def intento_sin_orden(cliente, session, presupuesto, mp):
    estudio_id, paciente = presupuesto
    h = headers(paciente)
    base = f"/paciente/estudios/{estudio_id}"
    url = f"{base}/mercadopago"
    cotizacion = await ok(await cliente.get(url, headers=h))
    mp.falla_antes_de_crear = ErrorNegocio("MERCADOPAGO_NO_DISPONIBLE", "Tiempo de espera agotado.", 502)
    datos = {"cotizacion_token": cotizacion["cotizacion_token"]}
    assert (await cliente.post(url, headers=h, json=datos)).status_code == 502

    intento = await session.scalar(select(IntentoMercadoPago))
    assert intento is not None and intento.orden_id is None
    intento.creado_at = ahora() - timedelta(hours=25)
    intento.envio_reintentar_at = intento.creado_at + timedelta(seconds=30)
    await session.commit()
    return h, base, intento


@pytest.mark.parametrize("accion", ["", "/verificar", "/cancelar"])
async def test_busqueda_vacia_cierra_intento_vencido(cliente, session, intento_sin_orden, mp, accion):
    h, base, intento = intento_sin_orden
    url = f"{base}/mercadopago"
    datos = {"intento_referencia": intento.referencia} if accion == "/cancelar" else {}

    respuesta = await ok(await cliente.post(f"{url}{accion}", headers=h, json=datos))
    assert respuesta["estado"] == "disponible"
    repetida = await ok(await cliente.post(f"{url}/verificar", headers=h))
    assert repetida["estado"] == "disponible"
    await session.refresh(intento)
    assert intento.estado == "cerrado" and intento.orden_id is None
    assert len(mp.pedidos) == 1
    assert await session.scalar(select(func.count()).select_from(Pago)) == 0
    assert (await cliente.post(f"{base}/pagar", headers=h)).status_code == 200


@pytest.mark.parametrize("reserva_migrada", [False, True])
async def test_busqueda_vacia_respeta_la_vigencia_del_ultimo_envio(
    cliente, session, intento_sin_orden, reserva_migrada
):
    h, base, intento = intento_sin_orden
    intento.envio_reintentar_at = intento.creado_at if reserva_migrada else ahora() - timedelta(hours=2)
    await session.commit()

    respuesta = await ok(await cliente.post(f"{base}/mercadopago/verificar", headers=h))
    assert respuesta["estado"] == "pendiente"
    assert (await cliente.post(f"{base}/pagar", headers=h)).status_code == 409


async def test_busqueda_vacia_no_cierra_si_cambio_la_reserva(
    cliente, session, intento_sin_orden, mp, monkeypatch
):
    h, base, intento = intento_sin_orden

    async def reserva_actualizada(*_):
        # Simula un cambio en la reserva entre la consulta y la adquisición del bloqueo.
        intento.envio_reintentar_at = ahora() + timedelta(seconds=30)
        await session.flush()
        return None

    monkeypatch.setattr(mp, "buscar_orden", reserva_actualizada)
    respuesta = await ok(await cliente.post(f"{base}/mercadopago/verificar", headers=h))
    assert respuesta["estado"] == "pendiente"
    assert (await cliente.post(f"{base}/pagar", headers=h)).status_code == 409


async def test_busqueda_fallida_conserva_intento_vencido(cliente, intento_sin_orden, mp, monkeypatch):
    h, base, _ = intento_sin_orden

    async def falla(*_):
        raise ErrorNegocio("MERCADOPAGO_NO_DISPONIBLE", "No pudimos consultar la orden.", 502)

    monkeypatch.setattr(mp, "buscar_orden", falla)
    assert (await cliente.post(f"{base}/mercadopago/verificar", headers=h)).status_code == 502
    assert (await ok(await cliente.get(f"{base}/mercadopago", headers=h)))["estado"] == "pendiente"
    assert (await cliente.post(f"{base}/pagar", headers=h)).status_code == 409


async def test_intento_vencido_recupera_una_orden_acreditada(cliente, intento_sin_orden, mp):
    h, base, intento = intento_sin_orden
    monto = str(intento.monto_ars)
    mp.orden = OrdenMercadoPago(
        id=ORDEN_ID,
        external_reference=intento.referencia,
        currency="ARS",
        total_amount=monto,
        total_paid_amount=monto,
        status="processed",
        status_detail="accredited",
    )

    respuesta = await ok(await cliente.post(f"{base}/mercadopago/verificar", headers=h))
    assert respuesta["estado"] == "acreditado"
    assert len(mp.pedidos) == 1


@pytest.mark.parametrize("intento_previo", [None, "failed", "canceled"])
async def test_cuotas_con_interes_acreditan_el_monto_original(
    cliente, session, presupuesto, mp, intento_previo
) -> None:
    estudio_id, paciente = presupuesto
    h = headers(paciente)
    url = f"/paciente/estudios/{estudio_id}/mercadopago"
    cotizacion = await ok(await cliente.get(url, headers=h))
    await ok(await cliente.post(url, json={"cotizacion_token": cotizacion["cotizacion_token"]}, headers=h))
    assert mp.orden is not None
    mp.orden.status = "processed"
    mp.orden.status_detail = "accredited"
    mp.orden.total_paid_amount = "800000.00"
    mp.orden.transactions = TransaccionesDeOrden.model_validate(
        {
            "payments": [
                *([{"status": intento_previo, "amount": "750000.00"}] if intento_previo else []),
                {
                    "amount": "750000.00",
                    "paid_amount": "800000.00",
                    "status": "processed",
                    "status_detail": "accredited",
                    "payment_method": {"installments": 3},
                },
            ],
        }
    )
    resultado = await ok(await cliente.post(f"{url}/verificar", headers=h))
    assert resultado["estado"] == "acreditado"
    assert await session.scalar(select(func.count()).select_from(Pago)) == 1
    assert await session.scalar(select(Pago.monto_usd)) == Decimal("500.00")


async def test_cancelar_recupera_orden_y_libera_efectivo(cliente, session, presupuesto, mp) -> None:
    estudio_id, paciente = presupuesto
    h = headers(paciente)
    url = f"/paciente/estudios/{estudio_id}/mercadopago"
    cotizacion = await ok(await cliente.get(url, headers=h))
    mp.falla = True
    assert (
        await cliente.post(url, json={"cotizacion_token": cotizacion["cotizacion_token"]}, headers=h)
    ).status_code == 502
    pendiente = await ok(await cliente.get(url, headers=h))
    assert pendiente["checkout_url"] is None
    cancelar = {"intento_referencia": pendiente["intento_referencia"]}
    for _ in range(2):
        assert (await ok(await cliente.post(f"{url}/cancelar", json=cancelar, headers=h)))[
            "estado"
        ] == "disponible"
    assert mp.cancelaciones == 1
    assert await session.scalar(select(func.count()).select_from(Pago)) == 0
    assert (await flujos.pagar(cliente, paciente, estudio_id))["referencia"].startswith("SIM-")


async def test_cancelar_mientras_se_acredita_registra_mp(cliente, session, presupuesto, mp) -> None:
    estudio_id, paciente = presupuesto
    h = headers(paciente)
    url = f"/paciente/estudios/{estudio_id}/mercadopago"
    cotizacion = await ok(await cliente.get(url, headers=h))
    pendiente = await ok(
        await cliente.post(url, json={"cotizacion_token": cotizacion["cotizacion_token"]}, headers=h)
    )
    datos = {"intento_referencia": pendiente["intento_referencia"]}
    mp.acreditar_al_cancelar = True
    resultado = await ok(await cliente.post(f"{url}/cancelar", json=datos, headers=h))
    assert resultado["estado"] == "acreditado"
    r = await cliente.post(f"/paciente/estudios/{estudio_id}/pagar", headers=h)
    assert r.status_code == 409
    assert await session.scalar(select(func.count()).select_from(Pago)) == 1


async def test_cancelar_desde_otra_pestana_no_cancela_un_intento_nuevo(cliente, presupuesto, mp) -> None:
    estudio_id, paciente = presupuesto
    h = headers(paciente)
    url = f"/paciente/estudios/{estudio_id}/mercadopago"
    cotizacion = await ok(await cliente.get(url, headers=h))
    pendiente = await ok(
        await cliente.post(url, json={"cotizacion_token": cotizacion["cotizacion_token"]}, headers=h)
    )
    datos = {"intento_referencia": pendiente["intento_referencia"]}
    disponible = await ok(await cliente.post(f"{url}/cancelar", json=datos, headers=h))
    nuevo = await ok(
        await cliente.post(url, json={"cotizacion_token": disponible["cotizacion_token"]}, headers=h)
    )
    stale = await ok(await cliente.post(f"{url}/cancelar", json=datos, headers=h))
    assert stale["intento_referencia"] == nuevo["intento_referencia"] != pendiente["intento_referencia"]
    assert mp.cancelaciones == 1


async def test_cancelacion_rechazada_conserva_el_intento_y_el_bloqueo(
    cliente, session, presupuesto, mp
) -> None:
    estudio_id, paciente = presupuesto
    h = headers(paciente)
    base = f"/paciente/estudios/{estudio_id}"
    url = f"{base}/mercadopago"
    cotizacion = await ok(await cliente.get(url, headers=h))
    pendiente = await ok(
        await cliente.post(url, json={"cotizacion_token": cotizacion["cotizacion_token"]}, headers=h)
    )
    assert mp.orden is not None
    mp.orden.status = "action_required"
    mp.orden.status_detail = "waiting_payment"
    mp.rechazar_cancelacion = True
    datos = {"intento_referencia": pendiente["intento_referencia"]}
    for _ in range(2):
        resultado = await ok(await cliente.post(f"{url}/cancelar", json=datos, headers=h))
        assert resultado["estado"] == "pendiente" and resultado["cancelacion_rechazada"]
    assert mp.cancelaciones == 1
    actual = await ok(await cliente.get(url, headers=h))
    assert actual["cancelacion_rechazada"]
    rechazo = await cliente.post(f"{base}/pagar", headers=h)
    assert rechazo.status_code == 409 and rechazo.json()["code"] == "MERCADOPAGO_PENDIENTE"
    assert await session.scalar(select(func.count()).select_from(Pago)) == 0
