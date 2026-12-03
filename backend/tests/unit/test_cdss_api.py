"""Adaptador del Módulo 4 (CDSS · genExoma) contra un servidor HTTP local que imita su contrato."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from app.config import Settings
from app.integrations.cdss_api import CdssApi
from app.integrations.ports import ErrorCdss

PEDIDOS: list[dict[str, Any]] = []
RESPUESTAS: list[dict[str, Any]] = []


class _Falso(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass

    def _responder(self, metodo: str) -> None:
        largo = int(self.headers.get("Content-Length") or 0)
        cuerpo = json.loads(self.rfile.read(largo)) if largo else None
        PEDIDOS.append(
            {
                "metodo": metodo,
                "ruta": self.path,
                "cabeceras": dict(self.headers),
                "cuerpo": cuerpo,
            }
        )
        r = RESPUESTAS[min(len(PEDIDOS), len(RESPUESTAS)) - 1]
        datos = r["cuerpo"] if isinstance(r["cuerpo"], bytes) else json.dumps(r["cuerpo"]).encode()
        self.send_response(r["status"])
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)

    def do_GET(self) -> None:
        self._responder("GET")

    def do_POST(self) -> None:
        self._responder("POST")

    def do_PUT(self) -> None:
        self._responder("PUT")


@pytest.fixture
def servidor() -> Iterator[str]:
    PEDIDOS.clear()
    RESPUESTAS[:] = [{"status": 200, "cuerpo": {}}]
    srv = HTTPServer(("127.0.0.1", 0), _Falso)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def _api(url: str) -> CdssApi:
    api = CdssApi(Settings(cdss_api_key="clave-grupo-3"))
    api._base_url = url  # el servidor local es http; el constructor exige https
    return api


async def test_diagnosticar_compatible_y_empate(servidor: str) -> None:
    RESPUESTAS[:] = [
        {
            "status": 200,
            "cuerpo": {
                "compatible": True,
                "estrategia": "MAYOR_CANTIDAD_CARDINALES",
                "patologias": [
                    {"codigo": "FABRY", "nombre": "Enfermedad de Fabry"},
                    {"codigo": "GAUCHER", "nombre": "Enfermedad de Gaucher"},
                ],
                "ranking": [
                    {
                        "codigo": "FABRY",
                        "puntaje": 1,
                        "cardinales_coincidentes": 1,
                        "sintomas_coincidentes": 2,
                    },
                    {
                        "codigo": "GAUCHER",
                        "puntaje": 1,
                        "cardinales_coincidentes": 1,
                        "sintomas_coincidentes": 1,
                    },
                ],
                "mensaje": None,
            },
        }
    ]
    r = await _api(servidor).diagnosticar(sintomas=["247398009", "29738008", "16294009"])
    assert r.compatible is True
    assert r.estrategia == "MAYOR_CANTIDAD_CARDINALES"
    assert [p.codigo for p in r.patologias] == ["FABRY", "GAUCHER"]
    assert r.ranking[0].sintomas_coincidentes == 2
    pedido = PEDIDOS[0]
    assert pedido["metodo"] == "POST"
    assert pedido["ruta"] == "/api/v1/diagnostico"
    assert pedido["cabeceras"]["X-API-Key"] == "clave-grupo-3"
    assert pedido["cuerpo"] == {"sintomas": ["247398009", "29738008", "16294009"]}


async def test_diagnosticar_no_compatible(servidor: str) -> None:
    RESPUESTAS[:] = [
        {
            "status": 200,
            "cuerpo": {
                "compatible": False,
                "estrategia": "MENOR_DIFERENCIA",
                "patologias": [],
                "ranking": [],
                "mensaje": "no compatible con patologías lisosomales",
            },
        }
    ]
    r = await _api(servidor).diagnosticar(sintomas=["386661006"])
    assert r.compatible is False
    assert r.patologias == ()
    assert r.mensaje == "no compatible con patologías lisosomales"


async def test_patologias_estrategias_y_configuracion(servidor: str) -> None:
    RESPUESTAS[:] = [
        {
            "status": 200,
            "cuerpo": [
                {
                    "codigo": "FABRY",
                    "nombre": "Enfermedad de Fabry",
                    "sintomas": [
                        {"snomed_codigo": "247398009", "termino": "Dolor neuropático", "es_cardinal": True}
                    ],
                }
            ],
        },
        {
            "status": 200,
            "cuerpo": [
                {"codigo": "MAYOR_CANTIDAD_SINTOMAS", "descripcion": "Más síntomas"},
                {"codigo": "MENOR_DIFERENCIA", "descripcion": "Menos faltantes"},
            ],
        },
        {"status": 200, "cuerpo": {"cliente": "Grupo 3", "estrategia": "MAYOR_CANTIDAD_CARDINALES"}},
        {"status": 200, "cuerpo": {"cliente": "Grupo 3", "estrategia": "MENOR_DIFERENCIA"}},
    ]
    api = _api(servidor)
    pats = await api.patologias()
    assert pats[0].codigo == "FABRY" and pats[0].sintomas[0].es_cardinal is True
    ests = await api.estrategias()
    assert [e.codigo for e in ests] == ["MAYOR_CANTIDAD_SINTOMAS", "MENOR_DIFERENCIA"]
    cfg = await api.configuracion()
    assert cfg.cliente == "Grupo 3" and cfg.estrategia == "MAYOR_CANTIDAD_CARDINALES"
    nueva = await api.cambiar_estrategia(estrategia="MENOR_DIFERENCIA")
    assert nueva.estrategia == "MENOR_DIFERENCIA"
    assert PEDIDOS[3]["metodo"] == "PUT"
    assert PEDIDOS[3]["ruta"] == "/api/v1/configuracion/estrategia"
    assert PEDIDOS[3]["cuerpo"] == {"estrategia": "MENOR_DIFERENCIA"}


async def test_health_no_manda_api_key_y_maneja_503_y_caida(servidor: str) -> None:
    RESPUESTAS[:] = [
        {"status": 200, "cuerpo": {"status": "ok", "db": "ok"}},
        {
            "status": 503,
            "cuerpo": {
                "detail": "El CDSS no puede conectarse con su base de datos.",
                "codigo": "SERVICIO_NO_DISPONIBLE",
            },
        },
    ]
    api = _api(servidor)
    s1 = await api.salud()
    assert s1.disponible is True and s1.status == "ok" and s1.db == "ok"
    assert "X-API-Key" not in PEDIDOS[0]["cabeceras"]

    s2 = await api.salud()
    assert s2.disponible is False
    assert s2.detalle == "El CDSS no puede conectarse con su base de datos."

    s3 = await _api("http://127.0.0.1:1").salud()
    assert s3.disponible is False and s3.status == "sin_respuesta"


async def test_422_extrae_errores_por_campo(servidor: str) -> None:
    RESPUESTAS[:] = [
        {
            "status": 422,
            "cuerpo": {
                "detail": "Los datos enviados no son válidos.",
                "codigo": "DATOS_INVALIDOS",
                "errores": [{"campo": "sintomas.0", "mensaje": "No es un código SNOMED CT."}],
            },
        }
    ]
    with pytest.raises(ErrorCdss) as e:
        await _api(servidor).diagnosticar(sintomas=["1"])
    assert e.value.status == 422
    assert e.value.codigo == "DATOS_INVALIDOS"
    assert e.value.detalles[0].ruta == "sintomas.0"


@pytest.mark.parametrize(
    ("status", "codigo"),
    [
        (401, "API_KEY_INVALIDA"),
        (404, "RUTA_INEXISTENTE"),
        (405, "METODO_NO_PERMITIDO"),
        (500, "ERROR_INTERNO"),
    ],
)
async def test_errores_http(servidor: str, status: int, codigo: str) -> None:
    RESPUESTAS[:] = [{"status": status, "cuerpo": {"detail": "Fallo", "codigo": codigo}}]
    with pytest.raises(ErrorCdss) as e:
        await _api(servidor).configuracion()
    assert e.value.status == status and e.value.codigo == codigo


@pytest.mark.parametrize("cuerpo", [b"no es json", [], {"compatible": "si"}])
async def test_respuesta_mal_formada(servidor: str, cuerpo: Any) -> None:
    RESPUESTAS[:] = [{"status": 200, "cuerpo": cuerpo}]
    with pytest.raises(ErrorCdss):
        await _api(servidor).diagnosticar(sintomas=["247398009"])


async def test_sin_conexion_lanza_error_cdss() -> None:
    with pytest.raises(ErrorCdss) as e:
        await _api("http://127.0.0.1:1").diagnosticar(sintomas=["247398009"])
    assert e.value.status == 0


def test_exige_api_key_y_https() -> None:
    with pytest.raises(RuntimeError, match="CDSS_API_KEY"):
        CdssApi(Settings(cdss_api_key=""))
    with pytest.raises(RuntimeError, match="https"):
        CdssApi(Settings(cdss_api_key="k", cdss_api_url="http://genexoma.onrender.com"))
