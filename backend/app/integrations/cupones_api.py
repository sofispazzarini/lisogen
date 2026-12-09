"""Adaptador de la API de Cupones de Exoma Care (Supabase, REST/JSON).

Autenticación: `X-API-Key` con la clave del grupo (no se envía `p_grupo_id` ni `Authorization`). Los IDs
de médicos, pacientes y gerente son los de LisoGen, pasados como texto: la API sólo los guarda.

Los pedidos que modifican datos no se reintentan solos: ante un timeout el Cupón pudo haberse procesado
igual (`ErrorCupones.incierto`), así que quien llama consulta el estado antes de repetir. Usa `requests`
en un hilo."""

import asyncio
from typing import Any

import requests

from app.config import Settings
from app.integrations.ports import CuponExterno, ErrorCupones

TIMEOUT_SEG = 15


class CuponesApi:
    def __init__(self, settings: Settings) -> None:
        if not settings.cupones_api_key:
            raise RuntimeError("CUPONES_MODO=api requiere CUPONES_API_KEY (la clave del grupo)")
        self._base = settings.cupones_api_url.rstrip("/")
        if not self._base.startswith("https://"):
            raise RuntimeError("CUPONES_API_URL tiene que ser https:// (la clave viaja en un encabezado)")
        self._key = settings.cupones_api_key
        self._gerente = settings.cupones_gerente_id

    def _gerente_de(self, gerente_id: int) -> str:
        """La API admite un solo Gerente por grupo (403 si es otro): si está configurado el del grupo,
        todos los Gerentes Médicos de LisoGen operan con ese (S45)."""
        return str(self._gerente if self._gerente is not None else gerente_id)

    def _llamar(
        self, ruta: str, cuerpo: dict[str, Any] | None = None, params: dict[str, Any] | None = None
    ) -> Any:
        """POST (o GET si no hay cuerpo) bloqueante (corre en un hilo). Devuelve el JSON de la respuesta."""
        try:
            if cuerpo is None:
                r = requests.get(
                    f"{self._base}{ruta}",
                    headers={"X-API-Key": self._key},
                    params=params,
                    timeout=TIMEOUT_SEG,
                )
            else:
                r = requests.post(
                    f"{self._base}{ruta}", headers={"X-API-Key": self._key}, json=cuerpo, timeout=TIMEOUT_SEG
                )
        except requests.RequestException as e:
            raise ErrorCupones(f"API de Cupones sin respuesta ({type(e).__name__})", incierto=True) from e
        if r.status_code >= 400:
            raise ErrorCupones(
                f"API de Cupones HTTP {r.status_code}: {_detalle(r)}",
                status=r.status_code,
                incierto=r.status_code >= 500,
            )
        try:
            return r.json()
        except ValueError as e:
            raise ErrorCupones("API de Cupones devolvió una respuesta que no es JSON") from e

    async def generar(self, *, gerente_id: int, descuento_pct: int, cantidad: int) -> list[CuponExterno]:
        """`POST /generar_cupones_gerencia`: crea el lote (vencen a los 30 días; un gerente por grupo)."""
        datos = await asyncio.to_thread(
            self._llamar,
            "/generar_cupones_gerencia",
            {
                "p_gerente_id": self._gerente_de(gerente_id),
                "p_cantidad": cantidad,
                "p_porcentaje_descuento": descuento_pct,
            },
        )
        if not isinstance(datos, list) or len(datos) != cantidad:
            raise ErrorCupones("API de Cupones devolvió un lote que no coincide con lo pedido")
        cupones = []
        for fila in datos:
            codigo = str(fila.get("codigo_cupon") or "") if isinstance(fila, dict) else ""
            if not codigo:
                raise ErrorCupones("API de Cupones devolvió un Cupón sin código")
            cupones.append(CuponExterno(codigo))
        return cupones

    async def asignar_a_medico(self, *, gerente_id: int, medico_id: int, codigo: str) -> None:
        """`POST /asignar_cupon_a_medico`: el Cupón debe ser del gerente y estar disponible."""
        await self._confirmar(
            "/asignar_cupon_a_medico",
            {"p_gerente_id": self._gerente_de(gerente_id), "p_medico_id": str(medico_id), "p_codigo": codigo},
        )

    async def asignar_a_paciente(self, *, medico_id: int, paciente_id: int, codigo: str) -> None:
        """`POST /asignar_cupon_a_paciente`: un solo Cupón por Paciente en el grupo (409 si ya tuvo uno)."""
        await self._confirmar(
            "/asignar_cupon_a_paciente",
            {"p_medico_id": str(medico_id), "p_paciente_id": str(paciente_id), "p_codigo": codigo},
        )

    async def canjear(self, *, paciente_id: int, codigo: str) -> None:
        """`POST /canjear_cupon`: valida grupo, Paciente, estado y vencimiento, y lo marca usado."""
        await self._confirmar("/canjear_cupon", {"p_paciente_id": str(paciente_id), "p_codigo": codigo})

    async def fue_canjeado(self, *, codigo: str) -> bool:
        """`GET /cupones?estado=usado`: recorre las páginas (máx. 100 por vez) buscando el código.
        Sólo lee: se usa para saber si un canje sin respuesta llegó a aplicarse."""
        desde = 0
        while True:
            datos = await asyncio.to_thread(
                self._llamar, "/cupones", None, {"estado": "usado", "limit": 100, "offset": desde}
            )
            items = datos.get("items") if isinstance(datos, dict) else None
            if not isinstance(items, list):
                raise ErrorCupones("API de Cupones devolvió un listado que no se entiende")
            for fila in items:
                if isinstance(fila, dict) and codigo.lower() in {
                    str(fila.get(k) or "").lower() for k in ("codigo_cupon", "codigo")
                }:
                    return True
            desde += len(items)
            if not items or desde >= int(datos.get("total") or 0):
                return False

    async def _confirmar(self, ruta: str, cuerpo: dict[str, Any]) -> None:
        if await asyncio.to_thread(self._llamar, ruta, cuerpo) is not True:
            raise ErrorCupones(f"API de Cupones no confirmó la operación ({ruta})")


def _detalle(r: requests.Response) -> str:
    """`message` del cuerpo de error de la API (o el texto HTTP si no viene)."""
    try:
        datos = r.json()
        return str(datos.get("message") or datos.get("code") or r.reason)
    except (ValueError, AttributeError):
        return str(r.reason)
