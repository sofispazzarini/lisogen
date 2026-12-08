"""Errores de negocio con estado HTTP y cuerpo {code, message} en español."""

import unicodedata
from typing import Literal


class ErrorNegocio(Exception):
    """Error de una operación con un estado HTTP explícito.

    El 502 indica un fallo de un módulo externo. El 503 indica una operación
    indisponible por falta de configuración del servidor.
    """

    def __init__(
        self,
        code: str,
        message: str,
        status: Literal[401, 403, 404, 409, 422, 429, 502, 503] = 422,
        *,
        campos: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.campos = campos or []


class Conflicto(ErrorNegocio):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message, status=409)


class DiscrepanciaResultado(Conflicto):
    def __init__(self, huella: str, diferencias: list[dict[str, str]]) -> None:
        super().__init__(
            "CLASIFICACION_DISCREPANTE",
            "Revisá las diferencias de clasificación antes de confirmar el resultado.",
        )
        self.huella = huella
        self.diferencias = diferencias


class NoEncontrado(ErrorNegocio):
    def __init__(self, entidad: str, articulo: Literal["el", "la"] = "el") -> None:
        sin_tildes = unicodedata.normalize("NFKD", entidad).encode("ascii", "ignore").decode()
        codigo = sin_tildes.upper().replace(" ", "_")
        super().__init__(f"{codigo}_NO_ENCONTRADO", f"No encontramos {articulo} {entidad}.", 404)


class SinPermiso(ErrorNegocio):
    def __init__(self, message: str = "No tenés permiso para realizar esta acción.") -> None:
        super().__init__("SIN_PERMISO", message, status=403)
