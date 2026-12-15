"""FactEstudio: una fila por Estudio. Los días salen de los pasos ya armados para fact_paso_estado."""

from collections import defaultdict
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.domain.enums import ConceptoMov, EstadoEstudio, EstadoReaut, ResultadoOS, TipoResultado
from app.domain.reglas import TZ_AR
from app.etl.estaticas import ESTADO_EXTERNO, ESTADO_KEY, TRAMOS_DEUDA
from app.etl.estudio_base import ClavesEstudio
from app.etl.fact_paso_estado import CENTESIMO, dias, fecha_key, fines_terminales
from app.etl.fuente import Fila, Fuente

CERO = Decimal("0.00")
SECUENCIACION = {ESTADO_KEY[EstadoEstudio.EN_VIAJE_COREA]}
BIOINFORMATICA = {
    ESTADO_KEY[EstadoEstudio.EN_ANALISIS_BIOINFORMATICA],
    ESTADO_KEY[EstadoEstudio.EN_ANALISIS],
}

COLUMNAS = [
    "codigo_estudio", "fecha_alta_key", "fecha_fin_key", "paciente_key", "medico_key", "patologia_key",
    "obra_social_key", "centro_key", "perfil_key", "estado_actual_key", "tramo_deuda_key",
    "en_curso", "finalizado", "rechazado", "reautorizado_judicial", "positivo", "tiene_vus",
    "reextraccion", "inasistencias",
    "fecha_autorizacion", "fecha_pago", "fecha_turno", "fecha_extraccion", "fecha_envio_corea",
    "fecha_resultado",
    "dias_total", "dias_internos", "dias_externos", "dias_hasta_pago", "dias_hasta_extraccion",
    "dias_secuenciacion", "dias_bioinformatica",
    "monto_total", "monto_cobertura_os", "monto_descuento_cupon", "monto_paciente", "monto_cobrado",
    "deuda_actual", "dias_deuda",
]  # fmt: skip

_MARCADORES = ", ".join(":" + c for c in COLUMNAS)
INSERT = text(f"INSERT INTO fact_estudio ({', '.join(COLUMNAS)}) VALUES ({_MARCADORES})")  # noqa: S608


def _redondear(valor: Decimal) -> Decimal:
    return valor.quantize(CENTESIMO, ROUND_HALF_UP)


def _dias(desde: datetime | None, hasta: datetime | None) -> Decimal | None:
    if desde is None or hasta is None:
        return None
    return _redondear(dias(desde, hasta))


def _fecha(dt: datetime | None) -> Any:
    return dt.astimezone(TZ_AR).date() if dt else None


def tramo_deuda_key(dias_deuda: int | None) -> int:
    if dias_deuda is None:
        return 0
    for key, _, desde, hasta, _ in TRAMOS_DEUDA[1:]:
        if desde is not None and dias_deuda >= desde and (hasta is None or dias_deuda <= hasta):
            return key
    return 0


def _agrupar(filas: list[Fila], clave: str = "estudio_id") -> dict[int, list[Fila]]:
    grupos: dict[int, list[Fila]] = defaultdict(list)
    for f in filas:
        grupos[f[clave]].append(f)
    return grupos


def armar_filas(
    fuente: Fuente, claves: dict[int, ClavesEstudio], pasos: list[dict[str, Any]], corte: datetime
) -> list[dict[str, Any]]:
    pasos_por_codigo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in pasos:
        pasos_por_codigo[p["codigo_estudio"]].append(p)
    historial = _agrupar(fuente.historial)
    autorizaciones = _agrupar(fuente.autorizaciones)
    reautorizaciones = _agrupar(fuente.reautorizaciones)
    pagos = _agrupar(fuente.pagos)
    movimientos = _agrupar(fuente.movimientos)
    con_vus = {f["estudio_id"] for f in fuente.estudios_con_vus}
    con_reextraccion = {f["estudio_id"] for f in fuente.estudios_con_reextraccion}
    # FINALIZADO y RECHAZADO terminal (sin reautorización pendiente) cierran el Estudio.
    fines = fines_terminales(fuente)

    filas: list[dict[str, Any]] = []
    for e in fuente.estudios:
        c = claves[e["id"]]
        estado = e["estado"]
        mis_pasos = pasos_por_codigo.get(c.codigo, [])

        def primera_entrada(destino: EstadoEstudio, _id: int = e["id"]) -> datetime | None:
            return next(
                (h["created_at"] for h in historial.get(_id, []) if h["estado_nuevo"] == destino), None
            )

        def suma(keys: set[int] | None = None, externo: bool | None = None, _p: list = mis_pasos) -> Decimal:
            return sum(
                (
                    p["dias_en_estado"]
                    for p in _p
                    if (keys is None or p["estado_key"] in keys)
                    and (externo is None or ESTADO_EXTERNO[p["estado_key"]] == externo)
                ),
                CERO,
            )

        autorizado = [a for a in autorizaciones.get(e["id"], []) if a["resultado"] == ResultadoOS.AUTORIZADO]
        rechazado = any(a["resultado"] == ResultadoOS.RECHAZADO for a in autorizaciones.get(e["id"], []))
        reautorizado = any(r["estado"] == EstadoReaut.AUTORIZADA for r in reautorizaciones.get(e["id"], []))
        vigente = next((p for p in reversed(pagos.get(e["id"], [])) if p["anulado_at"] is None), None)
        fecha_pago = vigente["created_at"] if vigente else None
        extraccion = primera_entrada(EstadoEstudio.LISTO_PARA_RETIRAR)
        fin = e["finalizado_at"] or fines.get(e["id"]) or corte

        tiene_presupuesto = e["presupuesto_id"] is not None
        monto_paciente = e["monto_a_pagar_usd"] if tiene_presupuesto else None
        monto_cobrado = vigente["monto_usd"] if vigente else CERO
        cobertura_os = sum(
            (
                m["monto_usd"]
                for m in movimientos.get(e["id"], [])
                if m["concepto"] == ConceptoMov.PAGO_OBRA_SOCIAL
            ),
            CERO,
        )
        if monto_paciente is None or (estado == EstadoEstudio.RECHAZADO and not reautorizado):
            deuda = CERO
        else:
            deuda = max(monto_paciente - monto_cobrado, CERO)
        dias_deuda = (corte - e["emitido_at"]).days if deuda > 0 else None

        filas.append(
            {
                "codigo_estudio": c.codigo,
                "fecha_alta_key": fecha_key(e["created_at"]),
                "fecha_fin_key": fecha_key(e["finalizado_at"]) if e["finalizado_at"] else 0,
                "paciente_key": c.paciente_key,
                "medico_key": c.medico_key,
                "patologia_key": c.patologia_key,
                "obra_social_key": c.obra_social_key,
                "centro_key": c.centro_key,
                "perfil_key": c.perfil_key,
                "estado_actual_key": ESTADO_KEY.get(estado, 0),
                "tramo_deuda_key": tramo_deuda_key(dias_deuda),
                "en_curso": 0 if estado == EstadoEstudio.FINALIZADO or e["id"] in fines else 1,
                "finalizado": 1 if estado == EstadoEstudio.FINALIZADO else 0,
                "rechazado": 1 if rechazado else 0,
                "reautorizado_judicial": 1 if reautorizado else 0,
                "positivo": 1 if e["resultado"] == TipoResultado.POSITIVO else 0,
                "tiene_vus": 1 if e["id"] in con_vus else 0,
                "reextraccion": 1 if e["id"] in con_reextraccion else 0,
                "inasistencias": e["inasistencias"],
                "fecha_autorizacion": _fecha(autorizado[-1]["created_at"]) if autorizado else None,
                "fecha_pago": _fecha(fecha_pago),
                "fecha_turno": _fecha(e["turno_inicio"]),
                "fecha_extraccion": _fecha(extraccion),
                "fecha_envio_corea": _fecha(primera_entrada(EstadoEstudio.EN_VIAJE_COREA)),
                "fecha_resultado": _fecha(primera_entrada(EstadoEstudio.FINALIZADO)),
                "dias_total": _dias(e["created_at"], fin),
                "dias_internos": suma(externo=False),
                "dias_externos": suma(externo=True),
                "dias_hasta_pago": _dias(e["created_at"], fecha_pago),
                "dias_hasta_extraccion": _dias(e["created_at"], extraccion),
                "dias_secuenciacion": suma(SECUENCIACION),
                "dias_bioinformatica": suma(BIOINFORMATICA),
                "monto_total": e["monto_base_usd"],
                "monto_cobertura_os": cobertura_os,
                "monto_descuento_cupon": e["descuento_cupon_usd"] if tiene_presupuesto else CERO,
                "monto_paciente": monto_paciente,
                "monto_cobrado": monto_cobrado,
                "deuda_actual": deuda,
                "dias_deuda": dias_deuda,
            }
        )
    return filas


async def cargar(
    conn: AsyncConnection,
    fuente: Fuente,
    claves: dict[int, ClavesEstudio],
    pasos: list[dict[str, Any]],
    corte: datetime,
) -> None:
    filas = armar_filas(fuente, claves, pasos, corte)
    if filas:
        await conn.execute(INSERT, filas)
