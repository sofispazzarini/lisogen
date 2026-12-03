"""Adaptador HTTP del Módulo 4: CDSS (Sistema de soporte a la decisión clínica · genExoma).

Autenticación con `X-API-Key` (sólo en el backend; `/health` no pide clave). Usa `requests` en un hilo
con timeout `(10, 60)` para tolerar arranques en frío de Render."""

import asyncio
from typing import Any, Final, cast

import requests

from app.config import Settings
from app.integrations.ports import (
    ConfiguracionCdss,
    DetalleError,
    DiagnosticoCdss,
    ErrorCdss,
    EstrategiaCdss,
    EstrategiaInfoCdss,
    PatologiaCdss,
    PatologiaSugeridaCdss,
    PuestoRankingCdss,
    SaludCdss,
    SintomaCdss,
)

TIMEOUT: Final[tuple[int, int]] = (10, 60)
ESTRATEGIAS_VALIDAS: Final = frozenset(
    {"MAYOR_CANTIDAD_SINTOMAS", "MAYOR_CANTIDAD_CARDINALES", "MENOR_DIFERENCIA"}
)


class CdssApi:
    def __init__(self, settings: Settings) -> None:
        if not settings.cdss_api_key:
            raise RuntimeError("CDSS_MODO=api requiere CDSS_API_KEY (la clave del grupo)")
        url = settings.cdss_api_url.rstrip("/")
        if not url.startswith("https://"):
            raise RuntimeError("CDSS_API_URL tiene que ser https:// (la clave viaja en un encabezado)")
        self._base_url = url
        self._cabeceras = {"X-API-Key": settings.cdss_api_key}

    def _llamar(
        self, metodo: str, ruta: str, *, cuerpo: dict[str, Any] | None = None, autenticado: bool = True
    ) -> Any:
        headers = self._cabeceras if autenticado else None
        try:
            r = requests.request(
                metodo,
                f"{self._base_url}{ruta}",
                headers=headers,
                json=cuerpo,
                timeout=TIMEOUT,
            )
        except requests.RequestException as e:
            raise ErrorCdss(f"API de CDSS sin respuesta ({type(e).__name__})") from e
        if r.status_code >= 400:
            detalle, codigo, detalles = _parsear_error(r)
            raise ErrorCdss(
                f"API de CDSS HTTP {r.status_code}: {detalle or r.reason}",
                status=r.status_code,
                codigo=codigo,
                detalle=detalle,
                detalles=detalles,
            )
        try:
            return r.json()
        except ValueError as e:
            raise ErrorCdss("API de CDSS devolvió una respuesta que no es JSON") from e

    async def diagnosticar(self, *, sintomas: list[str]) -> DiagnosticoCdss:
        datos = await asyncio.to_thread(
            self._llamar, "POST", "/api/v1/diagnostico", cuerpo={"sintomas": sintomas}
        )
        if not isinstance(datos, dict):
            raise ErrorCdss("API de CDSS devolvió una respuesta de diagnóstico inválida")
        compatible = datos.get("compatible")
        estrategia = _validar_estrategia(datos.get("estrategia"))
        raw_patologias = datos.get("patologias")
        raw_ranking = datos.get("ranking")
        mensaje = datos.get("mensaje")
        if (
            not isinstance(compatible, bool)
            or not isinstance(raw_patologias, list)
            or not isinstance(raw_ranking, list)
            or (mensaje is not None and not isinstance(mensaje, str))
        ):
            raise ErrorCdss("API de CDSS devolvió un formato de diagnóstico inesperado")
        patologias = tuple(_parsear_patologia_sugerida(p) for p in raw_patologias)
        ranking = tuple(_parsear_puesto_ranking(r) for r in raw_ranking)
        return DiagnosticoCdss(
            compatible=compatible,
            estrategia=estrategia,
            patologias=patologias,
            ranking=ranking,
            mensaje=mensaje,
        )

    async def patologias(self) -> list[PatologiaCdss]:
        datos = await asyncio.to_thread(self._llamar, "GET", "/api/v1/patologias")
        if not isinstance(datos, list):
            raise ErrorCdss("API de CDSS devolvió un catálogo de patologías inválido")
        return [_parsear_patologia(p) for p in datos]

    async def estrategias(self) -> list[EstrategiaInfoCdss]:
        datos = await asyncio.to_thread(self._llamar, "GET", "/api/v1/estrategias")
        if not isinstance(datos, list):
            raise ErrorCdss("API de CDSS devolvió una lista de estrategias inválida")
        return [_parsear_estrategia_info(e) for e in datos]

    async def configuracion(self) -> ConfiguracionCdss:
        datos = await asyncio.to_thread(self._llamar, "GET", "/api/v1/configuracion")
        return _parsear_configuracion(datos)

    async def cambiar_estrategia(self, *, estrategia: EstrategiaCdss) -> ConfiguracionCdss:
        datos = await asyncio.to_thread(
            self._llamar,
            "PUT",
            "/api/v1/configuracion/estrategia",
            cuerpo={"estrategia": estrategia},
        )
        return _parsear_configuracion(datos)

    async def salud(self) -> SaludCdss:
        try:
            datos = await asyncio.to_thread(self._llamar, "GET", "/health", autenticado=False)
        except ErrorCdss as e:
            if e.status == 503:
                return SaludCdss(
                    disponible=False,
                    status="error",
                    db="error",
                    detalle=e.detalle or "El CDSS no puede conectarse con su base de datos.",
                )
            return SaludCdss(
                disponible=False,
                status="sin_respuesta",
                db="desconocido",
                detalle="El servicio CDSS no respondió.",
            )
        if not isinstance(datos, dict):
            return SaludCdss(
                disponible=False,
                status="invalido",
                db="desconocido",
                detalle="El servicio CDSS devolvió una respuesta inválida en /health.",
            )
        status_val = str(datos.get("status") or "desconocido")
        db_val = str(datos.get("db") or "desconocido")
        disponible = status_val.lower() == "ok" and db_val.lower() == "ok"
        return SaludCdss(disponible=disponible, status=status_val, db=db_val)


def _validar_estrategia(valor: Any) -> EstrategiaCdss:
    if not isinstance(valor, str) or valor not in ESTRATEGIAS_VALIDAS:
        raise ErrorCdss("API de CDSS devolvió una estrategia desconocida")
    return cast(EstrategiaCdss, valor)


def _parsear_patologia_sugerida(valor: Any) -> PatologiaSugeridaCdss:
    if not isinstance(valor, dict):
        raise ErrorCdss("API de CDSS devolvió una patología sugerida inválida")
    codigo, nombre = valor.get("codigo"), valor.get("nombre")
    if not isinstance(codigo, str) or not isinstance(nombre, str):
        raise ErrorCdss("API de CDSS devolvió una patología sugerida incompleta")
    return PatologiaSugeridaCdss(codigo=codigo, nombre=nombre)


def _parsear_puesto_ranking(valor: Any) -> PuestoRankingCdss:
    if not isinstance(valor, dict):
        raise ErrorCdss("API de CDSS devolvió un puesto de ranking inválido")
    codigo = valor.get("codigo")
    puntaje = valor.get("puntaje")
    cardinales = valor.get("cardinales_coincidentes")
    sintomas = valor.get("sintomas_coincidentes")
    if (
        not isinstance(codigo, str)
        or not isinstance(puntaje, int)
        or isinstance(puntaje, bool)
        or not isinstance(cardinales, int)
        or isinstance(cardinales, bool)
        or not isinstance(sintomas, int)
        or isinstance(sintomas, bool)
    ):
        raise ErrorCdss("API de CDSS devolvió un puesto de ranking incompleto")
    return PuestoRankingCdss(
        codigo=codigo,
        puntaje=puntaje,
        cardinales_coincidentes=cardinales,
        sintomas_coincidentes=sintomas,
    )


def _parsear_patologia(valor: Any) -> PatologiaCdss:
    if not isinstance(valor, dict):
        raise ErrorCdss("API de CDSS devolvió una patología inválida en el catálogo")
    codigo, nombre, raw_sintomas = valor.get("codigo"), valor.get("nombre"), valor.get("sintomas")
    if not isinstance(codigo, str) or not isinstance(nombre, str) or not isinstance(raw_sintomas, list):
        raise ErrorCdss("API de CDSS devolvió una patología incompleta en el catálogo")
    sintomas: list[SintomaCdss] = []
    for s in raw_sintomas:
        if not isinstance(s, dict):
            raise ErrorCdss("API de CDSS devolvió un síntoma inválido en el catálogo")
        snomed, termino, es_cardinal = s.get("snomed_codigo"), s.get("termino"), s.get("es_cardinal")
        if not isinstance(snomed, str) or not isinstance(termino, str) or not isinstance(es_cardinal, bool):
            raise ErrorCdss("API de CDSS devolvió un síntoma incompleto en el catálogo")
        sintomas.append(SintomaCdss(snomed_codigo=snomed, termino=termino, es_cardinal=es_cardinal))
    return PatologiaCdss(codigo=codigo, nombre=nombre, sintomas=tuple(sintomas))


def _parsear_estrategia_info(valor: Any) -> EstrategiaInfoCdss:
    if not isinstance(valor, dict):
        raise ErrorCdss("API de CDSS devolvió una estrategia inválida")
    codigo = _validar_estrategia(valor.get("codigo"))
    descripcion = valor.get("descripcion")
    if not isinstance(descripcion, str):
        raise ErrorCdss("API de CDSS devolvió una estrategia sin descripción")
    return EstrategiaInfoCdss(codigo=codigo, descripcion=descripcion)


def _parsear_configuracion(valor: Any) -> ConfiguracionCdss:
    if not isinstance(valor, dict):
        raise ErrorCdss("API de CDSS devolvió una configuración inválida")
    cliente = valor.get("cliente")
    estrategia = _validar_estrategia(valor.get("estrategia"))
    if not isinstance(cliente, str):
        raise ErrorCdss("API de CDSS devolvió configuración sin cliente")
    return ConfiguracionCdss(cliente=cliente, estrategia=estrategia)


def _parsear_error(r: requests.Response) -> tuple[str, str, tuple[DetalleError, ...]]:
    try:
        datos = r.json()
    except ValueError:
        return "", "", ()
    if not isinstance(datos, dict):
        return "", "", ()
    detail = datos.get("detail")
    detalle = detail if isinstance(detail, str) else ""
    cod = datos.get("codigo")
    codigo = cod if isinstance(cod, str) else ""
    raw_errores = datos.get("errores")
    detalles: list[DetalleError] = []
    if isinstance(raw_errores, list):
        for item in raw_errores:
            if isinstance(item, dict):
                campo = item.get("campo")
                mensaje = item.get("mensaje")
                if isinstance(campo, str) and isinstance(mensaje, str):
                    detalles.append(DetalleError(ruta=campo, mensaje=mensaje))
    return detalle, codigo, tuple(detalles)
