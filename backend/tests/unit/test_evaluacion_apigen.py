import pytest

from app.schemas.comun import FaseVariantes, VarianteResultado
from app.services.evaluacion_apigen import _pedido


@pytest.mark.parametrize(("fase", "copias_enviadas"), [("CIS", 1), ("TRANS", 2), (None, 0)])
def test_fase_en_herencia_recesiva(fase: FaseVariantes | None, copias_enviadas: int) -> None:
    variantes = [
        VarianteResultado(
            gen="GAA", nomenclatura=nomenclatura, clasificacion="PATOGENICA",
            clasificacion_apigen="patogenica", hallazgo_secundario=False, copias=1, fase=fase,
        )
        for nomenclatura in ("c.100A>G", "c.200T>C")
    ]
    pedido = _pedido(variantes, "autosomica_recesiva")
    assert len(pedido.variantes) == copias_enviadas
    assert bool(pedido.motivo) == (fase is None)
