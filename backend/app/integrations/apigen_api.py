"""Consultas del catálogo de bioinformática de Apigen."""

import asyncio
import re
from typing import Any, cast

import requests
from pydantic import ValidationError

from app.config import Settings
from app.domain.errores import ErrorNegocio
from app.integrations.ports import ResultadoDiagnostico, VarianteExterna
from app.schemas.comun import ClasificacionApigen, HallazgoApigen

CODIGOS_PATOLOGIA = {
    "asmd": "ASMD",
    "fabry": "FABRY",
    "gaucher": "GAUCHER",
    "mps 1": "MPS1",
    "pompe": "POMPE",
}


class ApigenNoDisponible(ErrorNegocio):
    def __init__(self) -> None:
        super().__init__(
            "APIGEN_NO_DISPONIBLE", "El catálogo de Apigen no está disponible. Intentá de nuevo.", 502
        )


class ApigenApi:
    def __init__(self, settings: Settings) -> None:
        if not settings.apigen_api_key:
            raise RuntimeError("APIGEN_MODO=api requiere APIGEN_API_KEY")
        if not settings.apigen_api_url.startswith("https://"):
            raise RuntimeError("APIGEN_API_URL tiene que usar https://")
        self._url = settings.apigen_api_url.rstrip("/")
        self._cabeceras = {"apikey": settings.apigen_api_key}

    def _llamar(
        self,
        metodo: str,
        ruta: str,
        *,
        params: dict[str, str | int] | None = None,
        cuerpo: dict[str, Any] | None = None,
    ) -> Any:
        try:
            respuesta = requests.request(
                metodo,
                f"{self._url}/{ruta}",
                headers=self._cabeceras,
                params=params,
                json=cuerpo,
                timeout=5,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise ApigenNoDisponible() from exc
        if respuesta.status_code == 400 and ruta in (
            "rpc/resultado_diagnostico",
            "rpc/hallazgos_secundarios",
        ):
            raise ErrorNegocio(
                "APIGEN_EVALUACION_RECHAZADA",
                "Apigen rechazó los datos de la evaluación. Revisá la selección.",
            )
        if respuesta.status_code != 200:
            raise ApigenNoDisponible()
        try:
            return respuesta.json()
        except ValueError as exc:
            raise ApigenNoDisponible() from exc

    def _filas(
        self,
        metodo: str,
        ruta: str,
        *,
        params: dict[str, str | int] | None = None,
        cuerpo: dict[str, Any] | None = None,
    ) -> list[Any]:
        resultado = self._llamar(metodo, ruta, params=params, cuerpo=cuerpo)
        if not isinstance(resultado, list):
            raise ApigenNoDisponible()
        return resultado

    async def genes_por_patologia(self, *, codigo: str, grupo_id: str | None = None) -> list[str]:
        cuerpo = {"p_patologia": codigo}
        if grupo_id is not None:
            cuerpo["p_grupo_id"] = grupo_id
        filas = await asyncio.to_thread(
            self._filas,
            "POST",
            "rpc/genes_por_patologia",
            cuerpo=cuerpo,
        )
        if not all(isinstance(gen, str) and gen for gen in filas):
            raise ApigenNoDisponible()
        return filas

    async def alta_patologia(
        self, *, grupo_id: str, codigo: str, nombre: str, genes: list[str], herencia: str
    ) -> None:
        filas = await asyncio.to_thread(
            self._filas,
            "POST",
            "rpc/alta_patologia",
            cuerpo={
                "p_grupo_id": grupo_id,
                "p_codigo": codigo,
                "p_nombre": nombre,
                "p_genes": genes,
                "p_herencia": herencia,
            },
        )
        if len(filas) != 1 or not isinstance(filas[0], dict) or filas[0].get("codigo") != codigo:
            raise ApigenNoDisponible()

    async def genes_hallazgos_secundarios(self) -> list[str]:
        filas = await asyncio.to_thread(
            self._filas, "GET", "genes_hallazgos_secundarios", params={"select": "gen"}
        )
        if not all(
            isinstance(fila, dict) and isinstance(fila.get("gen"), str) and fila["gen"] for fila in filas
        ):
            raise ApigenNoDisponible()
        return [fila["gen"] for fila in filas]

    async def _variantes(self, gen: str, limite: int, offset: int, filtro: str = "") -> list[VarianteExterna]:
        params: dict[str, str | int] = {
            "gen": f"eq.{gen}",
            "select": "id,hgvs_c,clasificacion",
            "order": "id",
            "limit": limite,
            "offset": offset,
        }
        if filtro:
            params["hgvs_c"] = filtro
        filas = await asyncio.to_thread(self._filas, "GET", "variantes", params=params)
        variantes = []
        for fila in filas:
            if not isinstance(fila, dict):
                raise ApigenNoDisponible()
            id_externo, nomenclatura = fila.get("id"), fila.get("hgvs_c")
            if not isinstance(id_externo, str) or not id_externo:
                raise ApigenNoDisponible()
            if not isinstance(nomenclatura, str) or not nomenclatura:
                raise ApigenNoDisponible()
            clasificacion = fila.get("clasificacion")
            if clasificacion not in (None, "patogenica", "probablemente_patogenica", "vus", "benigna"):
                raise ApigenNoDisponible()
            variantes.append(
                VarianteExterna(nomenclatura, id_externo, cast(ClasificacionApigen | None, clasificacion))
            )
        return variantes

    async def variantes_por_gen(
        self, *, gen: str, texto: str = "", limite: int = 50, offset: int = 0
    ) -> list[VarianteExterna]:
        # imatch permite buscar literalmente signos de HGVS como "_" y "*".
        filtro = f"imatch.{re.escape(texto)}" if texto else ""
        return await self._variantes(gen, limite, offset, filtro)

    async def variante_exacta(self, *, gen: str, nomenclatura: str) -> VarianteExterna | None:
        filtro = f"eq.{nomenclatura}"
        variantes = await self._variantes(gen, 1, 0, filtro)
        return next((v for v in variantes if v.nomenclatura == nomenclatura), None)

    @staticmethod
    def _herencias(filas: list[Any], campo: str) -> dict[str, str]:
        resultado = {}
        for fila in filas:
            if not isinstance(fila, dict):
                raise ApigenNoDisponible()
            clave, herencia = fila.get(campo), fila.get("herencia")
            if not isinstance(clave, str) or not isinstance(herencia, str):
                raise ApigenNoDisponible()
            resultado[clave] = herencia
        return resultado

    async def herencias_patologias(self, *, grupo_id: str | None) -> dict[str, str]:
        filas = await asyncio.to_thread(
            self._filas,
            "POST",
            "rpc/listar_patologias",
            cuerpo={"p_grupo_id": grupo_id} if grupo_id else {},
        )
        return self._herencias(filas, "codigo")

    async def herencias_secundarios(self) -> dict[str, str]:
        filas = await asyncio.to_thread(
            self._filas,
            "GET",
            "genes_hallazgos_secundarios",
            params={"select": "gen,herencia"},
        )
        return self._herencias(filas, "gen")

    async def resultado_diagnostico(
        self, *, codigo: str, grupo_id: str | None, variantes: list[str]
    ) -> ResultadoDiagnostico:
        cuerpo: dict[str, Any] = {"p_patologia": codigo, "p_variantes": variantes}
        if grupo_id is not None:
            cuerpo["p_grupo_id"] = grupo_id
        resultado = await asyncio.to_thread(self._llamar, "POST", "rpc/resultado_diagnostico", cuerpo=cuerpo)
        if resultado not in ("positivo", "portador", "negativo"):
            raise ApigenNoDisponible()
        return cast(ResultadoDiagnostico, resultado.upper())

    async def evaluar_secundarios(
        self, *, variantes: list[str], excluir_patologias: list[str]
    ) -> list[HallazgoApigen]:
        filas = await asyncio.to_thread(
            self._filas,
            "POST",
            "rpc/hallazgos_secundarios",
            cuerpo={"p_variantes": variantes, "p_excluir_patologias": excluir_patologias},
        )
        try:
            return [HallazgoApigen.model_validate(fila) for fila in filas]
        except ValidationError as exc:
            raise ApigenNoDisponible() from exc
