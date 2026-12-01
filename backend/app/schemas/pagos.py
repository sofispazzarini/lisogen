from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.schemas.comun import Esquema


class CotizacionMercadoPago(Esquema):
    monto_usd: Decimal
    monto_ars: Decimal
    ars_por_usd: Decimal
    fuente: Literal["dolarapi", "respaldo"]
    fecha: datetime | None


class InicioMercadoPago(Esquema):
    cotizacion_token: str | None = Field(default=None, max_length=2048)


class CancelarMercadoPago(Esquema):
    intento_referencia: UUID


class EstadoMercadoPago(Esquema):
    estado: Literal["no_disponible", "disponible", "pendiente", "acreditado"]
    cotizacion: CotizacionMercadoPago | None = None
    cotizacion_token: str | None = None
    checkout_url: str | None = None
    intento_referencia: str | None = None
    cancelacion_rechazada: bool = False
