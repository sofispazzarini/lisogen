"""Regla 1: ningún código fuera de services/transiciones.py asigna `<algo>.estado` con un EstadoEstudio.

Complementa el guard en tiempo de ejecución de models/estudio.py con una revisión estática del código."""

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
PERMITIDO = APP / "services" / "transiciones.py"


def _asigna_estado_estudio(nodo: ast.AST) -> bool:
    if not isinstance(nodo, ast.Assign | ast.AugAssign | ast.AnnAssign):
        return False
    objetivos = nodo.targets if isinstance(nodo, ast.Assign) else [nodo.target]
    planos: list[ast.expr] = []
    for t in objetivos:
        planos.extend(t.elts if isinstance(t, ast.Tuple) else [t])
    valores = nodo.value.elts if isinstance(nodo.value, ast.Tuple) else [nodo.value]
    for t, v in zip(planos, valores * len(planos) if len(valores) == 1 else valores, strict=False):
        if not (isinstance(t, ast.Attribute) and t.attr == "estado"):
            continue
        texto_valor = ast.unparse(v) if v is not None else ""
        receptor = ast.unparse(t.value)
        if "EstadoEstudio" in texto_valor or receptor == "estudio" or receptor.endswith(".estudio"):
            return True
    return False


def test_solo_transicionar_asigna_estudio_estado() -> None:
    infractores = []
    for archivo in APP.rglob("*.py"):
        if archivo == PERMITIDO:
            continue
        for nodo in ast.walk(ast.parse(archivo.read_text(encoding="utf-8"))):
            if _asigna_estado_estudio(nodo):
                infractores.append(f"{archivo.relative_to(APP)}:{nodo.lineno}")
    assert infractores == [], f"Asignaciones a estudio.estado fuera de transicionar: {infractores}"


def test_el_detector_encuentra_asignaciones() -> None:
    for codigo in (
        "estudio.estado = EstadoEstudio.PAGADO",
        "e.estado = EstadoEstudio.FINALIZADO",
        "estudio.estado, x = EstadoEstudio.PAGADO, 1",
        "self.estudio.estado = destino",
    ):
        assert any(_asigna_estado_estudio(n) for n in ast.walk(ast.parse(codigo))), codigo
    for codigo in ("muestra.estado = EstadoMuestra.EN_LOTE", "lote.estado = EstadoLote.RECIBIDO"):
        assert not any(_asigna_estado_estudio(n) for n in ast.walk(ast.parse(codigo))), codigo


# --- Muestra y Lote: su historial (migración 0007) sólo se escribe si el cambio pasa por transiciones.py ----


def _asigna_estado_muestra_o_lote(nodo: ast.AST) -> bool:
    if not isinstance(nodo, ast.Assign | ast.AugAssign | ast.AnnAssign):
        return False
    objetivos = nodo.targets if isinstance(nodo, ast.Assign) else [nodo.target]
    planos: list[ast.expr] = []
    for t in objetivos:
        planos.extend(t.elts if isinstance(t, ast.Tuple) else [t])
    valores = nodo.value.elts if isinstance(nodo.value, ast.Tuple) else [nodo.value]
    for t, v in zip(planos, valores * len(planos) if len(valores) == 1 else valores, strict=False):
        if not (isinstance(t, ast.Attribute) and t.attr == "estado"):
            continue
        texto_valor = ast.unparse(v) if v is not None else ""
        receptor = ast.unparse(t.value).split(".")[-1].split("[")[0]
        if "EstadoMuestra" in texto_valor or "EstadoLote" in texto_valor or receptor in {"muestra", "lote"}:
            return True
    return False


def test_solo_transiciones_cambia_el_estado_de_muestras_y_lotes() -> None:
    infractores = []
    for archivo in APP.rglob("*.py"):
        if archivo == PERMITIDO:
            continue
        for nodo in ast.walk(ast.parse(archivo.read_text(encoding="utf-8"))):
            if _asigna_estado_muestra_o_lote(nodo):
                infractores.append(f"{archivo.relative_to(APP)}:{nodo.lineno}")
    assert infractores == [], (
        f"Usá cambiar_estado_muestra / cambiar_estado_lote (si no, no queda historial): {infractores}"
    )


def test_el_detector_de_muestras_y_lotes_encuentra_asignaciones() -> None:
    for codigo in (
        "muestra.estado = EstadoMuestra.EN_LOTE",
        "m.estado, m.parada_id = EstadoMuestra.EN_CAMINO_LAB_CENTRAL, 1",
        "por_id[mid].lote_id, por_id[mid].estado = lote.id, EstadoMuestra.EN_LOTE",
        "lote.estado, lote.recibido_at = EstadoLote.RECIBIDO, ahora()",
        "muestra.estado = estado_muestra",
    ):
        assert any(_asigna_estado_muestra_o_lote(n) for n in ast.walk(ast.parse(codigo))), codigo
    for codigo in ("turno.estado = EstadoTurno.AUSENTE", "parada.estado = EstadoParada.RECOGIDO"):
        assert not any(_asigna_estado_muestra_o_lote(n) for n in ast.walk(ast.parse(codigo))), codigo
