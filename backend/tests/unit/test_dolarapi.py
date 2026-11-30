from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import requests

from app.integrations import dolarapi

RESPALDO = Decimal("1500.00")


@pytest.mark.parametrize("venta", [None, "NaN", "-1", "0"])
def test_descarta_cotizacion_invalida(monkeypatch, venta) -> None:
    ahora = datetime.now(UTC)

    class Respuesta:
        status_code = 200

        def json(self):
            return {
                "moneda": "USD",
                "casa": "oficial",
                "venta": venta,
                "fechaActualizacion": ahora.isoformat(),
            }

    monkeypatch.setattr(requests, "get", lambda *a, **kw: Respuesta())
    assert dolarapi._consultar(ahora) is None


async def test_usa_venta_cache_y_respaldo(monkeypatch) -> None:
    class Respuesta:
        status_code = 200

        def json(self):
            return {
                "moneda": "USD",
                "casa": "oficial",
                "compra": "1600",
                "venta": "1615.23",
                "fechaActualizacion": datetime.now(UTC).isoformat(),
            }

    monkeypatch.setattr(requests, "get", lambda *a, **kw: Respuesta())
    cotizador = dolarapi.CotizadorDolar()
    buena = await cotizador.cotizar(RESPALDO)
    assert buena.ars_por_usd == Decimal("1615.23") and buena.fuente == "dolarapi"

    def timeout(*a, **kw):
        raise requests.Timeout()

    monkeypatch.setattr(requests, "get", timeout)
    cotizador._reconsultar_at = datetime.min.replace(tzinfo=UTC)
    assert await cotizador.cotizar(RESPALDO) == buena
    cotizador._ultima = dolarapi.Cotizacion(
        buena.ars_por_usd, "dolarapi", datetime.now(UTC) - timedelta(days=6)
    )
    assert await cotizador.cotizar(RESPALDO) == dolarapi.Cotizacion(RESPALDO, "respaldo", None)
