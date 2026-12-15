"""Dimensiones del negocio. Cada carga inserta la fila 0 (Sin dato) y devuelve el mapa id_origen → key."""

import csv
import hashlib
from dataclasses import dataclass
from datetime import date, datetime
from itertools import product
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import get_settings
from app.domain.reglas import TZ_AR
from app.etl import etiquetas as et
from app.etl.fuente import Fuente

REF = Path(__file__).with_name("ref")
SIN_CLASIFICAR = "Sin clasificar"
OTRAS_LISOSOMALES = "Otras lisosomales"
SIN_ESPECIALIDAD = "Sin especialidad"
OBRA_SOCIAL_PARTICULAR_KEY = 1

PerfilClave = tuple[str, str, str, str]


@dataclass
class Mapas:
    paciente: dict[int, int]
    medico: dict[int, int]
    patologia: dict[int, int]
    obra_social: dict[int, int]
    centro: dict[int, int]
    perfil: dict[PerfilClave, int]


def _csv(nombre: str, clave: str, valor: str) -> dict[str, str]:
    with (REF / nombre).open(encoding="utf-8", newline="") as f:
        return {fila[clave].strip(): fila[valor].strip() for fila in csv.DictReader(f)}


async def _insertar(conn: AsyncConnection, tabla: str, filas: list[dict[str, Any]]) -> None:
    columnas = list(filas[0])
    marcadores = ", ".join(":" + c for c in columnas)
    # tabla y columnas salen del código del ETL, nunca de datos de la fuente
    sql = f"INSERT INTO {tabla} ({', '.join(columnas)}) VALUES ({marcadores})"  # noqa: S608
    await conn.execute(text(sql), filas)


def _seudonimo(prefijo: str, sal: str, valor: object) -> str:
    return f"{prefijo}-{hashlib.md5(f'{sal}{valor}'.encode()).hexdigest()[:6]}"  # noqa: S324 (no es seguridad)


def _edad(nacimiento: date, al: date) -> int:
    return al.year - nacimiento.year - ((al.month, al.day) < (nacimiento.month, nacimiento.day))


def _grupo_etario(edad: int) -> str:
    if edad < 18:
        return "Pediátrico"
    return "Adulto" if edad < 65 else "Mayor"


def _rango_etario(edad: int) -> str:
    if edad >= 80:
        return "80+"
    desde = edad // 10 * 10
    return f"{desde}–{desde + 9}"


async def cargar_paciente(conn: AsyncConnection, fuente: Fuente, corte: datetime) -> dict[int, int]:
    sal = get_settings().bi_salt
    if not sal:
        raise RuntimeError("BI_SALT está vacía: los códigos de Paciente quedarían sin sal")
    filas: list[dict[str, Any]] = [
        {
            "paciente_key": 0,
            "paciente_id": None,
            "codigo_paciente": et.SIN_DATO,
            "codigo_familia": None,
            "grupo_etario": et.SIN_DATO,
            "rango_etario": et.SIN_DATO,
            "tiene_familiograma": None,
            "cant_familiares": None,
        }
    ]
    mapa: dict[int, int] = {}
    for key, p in enumerate(fuente.pacientes, start=1):
        referencia = p["primer_alta"] or corte
        edad = _edad(p["fecha_nacimiento"], referencia.astimezone(TZ_AR).date())
        filas.append(
            {
                "paciente_key": key,
                "paciente_id": p["id"],
                "codigo_paciente": _seudonimo("PAC", sal, p["id"]),
                "codigo_familia": _seudonimo("FAM", sal, p["familia_codigo"])
                if p["familia_codigo"]
                else None,
                "grupo_etario": _grupo_etario(edad),
                "rango_etario": _rango_etario(edad),
                "tiene_familiograma": p["familiograma_archivo_id"] is not None,
                "cant_familiares": p["cant_familiares"],
            }
        )
        mapa[p["id"]] = key
    await _insertar(conn, "dim_paciente", filas)
    return mapa


async def cargar_medico(conn: AsyncConnection, fuente: Fuente) -> dict[int, int]:
    filas: list[dict[str, Any]] = [
        {
            "medico_key": 0,
            "medico_id": None,
            "medico": et.SIN_DATO,
            "matricula": None,
            "especialidad": et.SIN_DATO,
        }
    ]
    mapa: dict[int, int] = {}
    for key, m in enumerate(fuente.medicos, start=1):
        filas.append(
            {
                "medico_key": key,
                "medico_id": m["id"],
                "medico": f"{m['apellido']}, {m['nombre']}",
                "matricula": m["matricula"],
                "especialidad": m["especialidad"] or SIN_ESPECIALIDAD,
            }
        )
        mapa[m["id"]] = key
    await _insertar(conn, "dim_medico", filas)
    return mapa


async def cargar_patologia(conn: AsyncConnection, fuente: Fuente) -> dict[int, int]:
    grupos = _csv("patologias.csv", "nombre", "grupo")
    filas: list[dict[str, Any]] = [
        {
            "patologia_key": 0,
            "patologia_id": None,
            "grupo": et.SIN_DATO,
            "patologia": et.SIN_DATO,
            "gen_principal": None,
        }
    ]
    mapa: dict[int, int] = {}
    for key, p in enumerate(fuente.patologias, start=1):
        filas.append(
            {
                "patologia_key": key,
                "patologia_id": p["id"],
                "grupo": grupos.get(p["nombre"], OTRAS_LISOSOMALES),
                "patologia": p["nombre"],
                "gen_principal": p["gen_principal"],
            }
        )
        mapa[p["id"]] = key
    await _insertar(conn, "dim_patologia", filas)
    return mapa


async def cargar_obra_social(conn: AsyncConnection, fuente: Fuente) -> dict[int, int]:
    tipos = _csv("obras_sociales.csv", "codigo_externo", "tipo_cobertura")
    cortos = _csv("obras_sociales.csv", "codigo_externo", "nombre_corto")
    filas: list[dict[str, Any]] = [
        {
            "obra_social_key": 0,
            "obra_social_id": None,
            "tipo_cobertura": et.SIN_DATO,
            "obra_social": et.SIN_DATO,
            "nombre_corto": et.SIN_DATO,
        },
        {
            "obra_social_key": OBRA_SOCIAL_PARTICULAR_KEY,
            "obra_social_id": None,
            "tipo_cobertura": "Particular",
            "obra_social": "Particular",
            "nombre_corto": "Particular",
        },
    ]
    mapa: dict[int, int] = {}
    for key, o in enumerate(fuente.obras_sociales, start=2):
        filas.append(
            {
                "obra_social_key": key,
                "obra_social_id": o["id"],
                "tipo_cobertura": tipos.get(o["codigo_externo"] or "", SIN_CLASIFICAR),
                "obra_social": o["nombre"],
                # Para los ejes del tablero; sin sigla en ref/obras_sociales.csv, el nombre recortado.
                "nombre_corto": cortos.get(o["codigo_externo"] or "") or o["nombre"][:30],
            }
        )
        mapa[o["id"]] = key
    await _insertar(conn, "dim_obra_social", filas)
    return mapa


async def cargar_centro(conn: AsyncConnection, fuente: Fuente) -> dict[int, int]:
    filas: list[dict[str, Any]] = [
        {
            "centro_key": 0,
            "centro_id": None,
            "provincia": et.SIN_DATO,
            "centro": et.SIN_DATO,
            "lat": None,
            "lng": None,
        }
    ]
    mapa: dict[int, int] = {}
    for key, c in enumerate(fuente.centros, start=1):
        filas.append(
            {
                "centro_key": key,
                "centro_id": c["id"],
                "provincia": c["provincia"],
                "centro": c["nombre"],
                "lat": c["latitud"],
                "lng": c["longitud"],
            }
        )
        mapa[c["id"]] = key
    await _insertar(conn, "dim_centro_extraccion", filas)
    return mapa


async def cargar_perfil(conn: AsyncConnection) -> dict[PerfilClave, int]:
    """Junk dimension: producto cartesiano de los valores posibles (no sólo de los que aparecen)."""
    combinaciones = product(
        et.TIPO_ESTUDIO.values(),
        et.PRIORIDAD.values(),
        [*et.TIPO_SOSPECHA.values(), et.SIN_DATO],
        [*et.RESULTADO.values(), et.SIN_RESULTADO],
    )
    filas: list[dict[str, Any]] = [
        {
            "perfil_key": 0,
            "tipo_estudio": et.SIN_DATO,
            "prioridad": et.SIN_DATO,
            "tipo_sospecha": et.SIN_DATO,
            "resultado": et.SIN_DATO,
        }
    ]
    mapa: dict[PerfilClave, int] = {}
    for key, combo in enumerate(combinaciones, start=1):
        tipo, prioridad, sospecha, resultado = combo
        filas.append(
            {
                "perfil_key": key,
                "tipo_estudio": tipo,
                "prioridad": prioridad,
                "tipo_sospecha": sospecha,
                "resultado": resultado,
            }
        )
        mapa[combo] = key
    await _insertar(conn, "dim_perfil_estudio", filas)
    return mapa


async def cargar(conn: AsyncConnection, fuente: Fuente, corte: datetime) -> Mapas:
    return Mapas(
        paciente=await cargar_paciente(conn, fuente, corte),
        medico=await cargar_medico(conn, fuente),
        patologia=await cargar_patologia(conn, fuente),
        obra_social=await cargar_obra_social(conn, fuente),
        centro=await cargar_centro(conn, fuente),
        perfil=await cargar_perfil(conn),
    )
