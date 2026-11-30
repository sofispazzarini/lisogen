"""Cotización oficial vendedora para los pagos de prueba."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal

import requests

URL_COTIZACION = "https://dolarapi.com/v1/dolares/oficial"
VIGENCIA_CACHE = timedelta(minutes=5)
ANTIGUEDAD_MAXIMA = timedelta(days=5)
PRECISION = Decimal("0.000001")


@dataclass(frozen=True)
class Cotizacion:
    ars_por_usd: Decimal
    fuente: Literal["dolarapi", "respaldo"]
    fecha: datetime | None


def _consultar(ahora: datetime) -> Cotizacion | None:
    try:
        respuesta = requests.get(URL_COTIZACION, timeout=3, allow_redirects=False)
        if respuesta.status_code != 200:
            return None
        datos = respuesta.json()
        if datos["moneda"] != "USD" or datos["casa"] != "oficial":
            return None
        venta = Decimal(str(datos["venta"]))
        fecha = datetime.fromisoformat(datos["fechaActualizacion"])
        if not venta.is_finite() or not PRECISION <= venta <= 1000000 or fecha.tzinfo is None:
            return None
        if not ahora - ANTIGUEDAD_MAXIMA <= fecha <= ahora + timedelta(minutes=5):
            return None
        return Cotizacion(venta.quantize(PRECISION), "dolarapi", fecha)
    except (requests.RequestException, ValueError, InvalidOperation, KeyError, TypeError):
        return None


class CotizadorDolar:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._ultima: Cotizacion | None = None
        self._reconsultar_at = datetime.min.replace(tzinfo=UTC)

    async def cotizar(self, respaldo: Decimal) -> Cotizacion:
        async with self._lock:
            ahora = datetime.now(UTC)
            if ahora >= self._reconsultar_at:
                vigente = await asyncio.to_thread(_consultar, ahora)
                if vigente is not None:
                    self._ultima = vigente
                self._reconsultar_at = ahora + (VIGENCIA_CACHE if vigente else timedelta(seconds=30))
            ultima = self._ultima
            if ultima is not None and ultima.fecha is not None and ahora - ultima.fecha <= ANTIGUEDAD_MAXIMA:
                return ultima
            return Cotizacion(respaldo.quantize(PRECISION), "respaldo", None)
