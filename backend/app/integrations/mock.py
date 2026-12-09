"""Adaptadores mock determinísticos: misma entrada → misma salida, sin red."""

import hashlib
import html
import math
import re
import secrets
import unicodedata
import uuid
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.integrations import familiograma_mapeo
from app.integrations.pdf import generar_pdf
from app.integrations.ports import (
    ConceptoSnomed,
    ConfiguracionCdss,
    CuponExterno,
    DiagnosticoCdss,
    EstadoRetiroFedex,
    EstrategiaCdss,
    EstrategiaInfoCdss,
    Familiograma,
    Parada,
    ParentescoCatalogo,
    PatologiaCdss,
    PatologiaSugeridaCdss,
    PersonaFamiliograma,
    PuestoRankingCdss,
    Punto,
    ReglaSospecha,
    RespuestaChat,
    ResultadoDiagnostico,
    RetiroFedex,
    SaludCdss,
    SintomaCdss,
    SolicitudExterna,
    VarianteExterna,
)
from app.models import SnomedConcepto
from app.schemas.comun import HallazgoApigen

GENES_POR_PATOLOGIA: Final = {
    "fabry": ["GLA"],
    "pompe": ["GAA"],
    "mps 1": ["IDUA"],
    "gaucher": ["GBA1"],
    "asmd": ["SMPD1"],
}
GENES_HALLAZGOS_SECUNDARIOS: Final = ["BRCA1", "BRCA2", "MLH1", "LDLR", "MYBPC3"]

# Una variante descripta en la literatura por gen + dos sintéticas determinísticas.
VARIANTES_CONOCIDAS: Final = {
    "GLA": "c.644A>G (p.Asn215Ser)",
    "GAA": "c.-32-13T>G",
    "IDUA": "c.1205G>A (p.Trp402Ter)",
    "GBA1": "c.1226A>G (p.Asn409Ser)",
    "SMPD1": "c.1829_1831del (p.Arg610del)",
    "BRCA1": "c.68_69del (p.Glu23ValfsTer17)",
    "BRCA2": "c.5946del (p.Ser1982ArgfsTer22)",
    "MLH1": "c.1852_1854del (p.Lys618del)",
    "LDLR": "c.1646G>A (p.Gly549Asp)",
    "MYBPC3": "c.1504C>T (p.Arg502Trp)",
}

# Mismos porcentajes que informa el catálogo real (IOMA 100, Medifé 70, OSPACP 50); OSPS/ANDINA/FEDERAL
# quedan como códigos de prueba para los tests.
COBERTURAS: Final = {
    "IOMA": Decimal(100),
    "MEDIFE": Decimal(70),
    "OSPACP": Decimal(50),
    "OSPS": Decimal(100),
    "ANDINA": Decimal(70),
    "FEDERAL": Decimal(50),
}


def _h(texto: str) -> int:
    return int(hashlib.sha256(texto.encode()).hexdigest(), 16)


def _normalizar(texto: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return sin_tildes.lower().strip()


class BioinformaticaMock:
    def __init__(self) -> None:
        self.patologias_del_grupo: dict[tuple[str, str], list[str]] = {}
        self.herencias_del_grupo: dict[tuple[str, str], str] = {}

    async def genes_por_patologia(self, *, codigo: str, grupo_id: str | None = None) -> list[str]:
        if grupo_id is not None:
            return list(self.patologias_del_grupo.get((grupo_id, codigo), []))
        return list(GENES_POR_PATOLOGIA.get("mps 1" if codigo == "MPS1" else codigo.lower(), []))

    async def alta_patologia(
        self, *, grupo_id: str, codigo: str, nombre: str, genes: list[str], herencia: str
    ) -> None:
        self.patologias_del_grupo[grupo_id, codigo] = list(genes)
        self.herencias_del_grupo[grupo_id, codigo] = herencia

    async def genes_hallazgos_secundarios(self) -> list[str]:
        return list(GENES_HALLAZGOS_SECUNDARIOS)

    async def variantes_por_gen(
        self, *, gen: str, texto: str = "", limite: int = 50, offset: int = 0
    ) -> list[VarianteExterna]:
        gen = gen.upper()
        variantes = []
        if gen in VARIANTES_CONOCIDAS:
            variantes.append(VarianteExterna(VARIANTES_CONOCIDAS[gen], f"VAR-{gen}-1", "patogenica"))
        base = _h(gen)
        bases = "ACGT"
        for i in (2, 3):
            pos = 100 + (base >> (i * 8)) % 1800
            ref, alt = bases[(base >> i) % 4], bases[(base >> (i + 2)) % 4]
            if ref == alt:
                alt = bases[(bases.index(ref) + 1) % 4]
            variantes.append(
                VarianteExterna(f"c.{pos}{ref}>{alt}", f"VAR-{gen}-{i}", "vus" if i == 2 else "benigna")
            )
        coincidencias = [v for v in variantes if texto.casefold() in v.nomenclatura.casefold()]
        return coincidencias[offset : offset + limite]

    async def variante_exacta(self, *, gen: str, nomenclatura: str) -> VarianteExterna | None:
        variantes = await self.variantes_por_gen(gen=gen)
        return next((v for v in variantes if v.nomenclatura == nomenclatura), None)

    async def herencias_patologias(self, *, grupo_id: str | None) -> dict[str, str]:
        propias = {
            codigo: valor for (grupo, codigo), valor in self.herencias_del_grupo.items() if grupo == grupo_id
        }
        return {
            "FABRY": "ligada_al_x",
            **dict.fromkeys(("ASMD", "GAUCHER", "MPS1", "POMPE"), "autosomica_recesiva"),
            **propias,
        }

    async def herencias_secundarios(self) -> dict[str, str]:
        return dict.fromkeys(GENES_HALLAZGOS_SECUNDARIOS, "dominante")

    async def resultado_diagnostico(
        self, *, codigo: str, grupo_id: str | None, variantes: list[str]
    ) -> ResultadoDiagnostico:
        genes = await self.genes_por_patologia(codigo=codigo, grupo_id=grupo_id)
        afectadas = {f"{g}:{VARIANTES_CONOCIDAS[g]}" for g in genes if g in VARIANTES_CONOCIDAS}
        copias = sum(v in afectadas for v in variantes)
        if copias == 0:
            return "NEGATIVO"
        herencias = await self.herencias_patologias(grupo_id=grupo_id)
        return "PORTADOR" if copias == 1 and herencias.get(codigo) == "autosomica_recesiva" else "POSITIVO"

    async def evaluar_secundarios(
        self, *, variantes: list[str], excluir_patologias: list[str]
    ) -> list[HallazgoApigen]:
        excluidos = {
            gen for codigo in excluir_patologias for gen in await self.genes_por_patologia(codigo=codigo)
        }
        herencias = await self.herencias_secundarios()
        hallazgos = []
        for gen, herencia in herencias.items():
            hgvs = VARIANTES_CONOCIDAS[gen]
            copias = variantes.count(f"{gen}:{hgvs}")
            if gen not in excluidos and copias >= (2 if herencia == "autosomica_recesiva" else 1):
                hallazgos.append(
                    HallazgoApigen(
                        gen=gen,
                        hgvs_c=hgvs,
                        clasificacion="patogenica",
                        condicion="Condición de ejemplo",
                        herencia=herencia,
                        copias=copias,
                    )
                )
        return hallazgos


class ObrasSocialesMock:
    """No guarda estado ni aplica las reglas de la API (una solicitud sólo se resuelve una vez, una demanda
    por vez). Los tests que necesitan que la API rechace un pedido usan `ObrasSocialesFalla`
    (tests/falsos.py)."""

    async def cobertura(self, *, codigo_obra_social: str, cantidad_genes: int) -> Decimal:
        return COBERTURAS.get(codigo_obra_social.upper(), Decimal(0))

    async def solicitar(
        self, *, codigo_obra_social: str, paciente_nombre: str, fecha: date, referencia: str
    ) -> SolicitudExterna:
        token = f"{_h(codigo_obra_social + referencia) % 10**12:012d}"
        return SolicitudExterna(
            id=f"mock-sol-{token}",
            estado="pendiente",
            url_autorizar=f"mock://simulacion/{token}/autorizar",
            url_rechazar=f"mock://simulacion/{token}/rechazar",
        )

    async def autorizar(
        self, *, solicitud: SolicitudExterna, porcentaje: Decimal | None = None
    ) -> SolicitudExterna:
        return replace(solicitud, estado="autorizada")

    async def rechazar(self, *, solicitud: SolicitudExterna, motivo: str) -> SolicitudExterna:
        return replace(solicitud, estado="rechazada")

    async def presentar_demanda(
        self, *, solicitud: SolicitudExterna, nombre_archivo: str, contenido: bytes
    ) -> SolicitudExterna:
        return replace(solicitud, estado="demanda_en_curso")


class FamiliogramaMock:
    """Mismo contrato que la API (valida el payload y devuelve un SVG), sin red: una lista de las personas."""

    async def generar(
        self, *, personas: list[PersonaFamiliograma], regla_sospecha: ReglaSospecha = "desactivada"
    ) -> Familiograma:
        familiograma_mapeo.a_payload(personas, regla_sospecha)  # mismas validaciones que antes de la API
        alto = 40 + 24 * len(personas)
        lineas = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="520" height="{alto}" viewBox="0 0 520 {alto}">',
            '<text x="10" y="24" font-family="sans-serif" font-size="16">Familiograma (simulado)</text>',
        ]
        for i, p in enumerate(personas):
            etiqueta = familiograma_mapeo.CATALOGO[p.parentesco]
            diagnostico = f" · {', '.join(d.nombre for d in p.diagnosticos)}" if p.diagnosticos else ""
            texto = html.escape(f"{etiqueta}: {p.nombre} {p.apellido}{diagnostico}")
            lineas.append(
                f'<text x="10" y="{52 + 24 * i}" font-family="sans-serif" font-size="13">{texto}</text>'
            )
        lineas.append("</svg>")
        return Familiograma(contenido="\n".join(lineas).encode(), mime="image/svg+xml")

    async def parentescos(self) -> list[ParentescoCatalogo]:
        return [ParentescoCatalogo(i, e) for i, e in familiograma_mapeo.CATALOGO.items()]


class SnomedCacheLocal:
    """Búsqueda en la caché local `snomed_concepto` (no sale a la red)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def buscar(self, *, texto: str, limite: int = 20) -> list[ConceptoSnomed]:
        texto = texto.strip()
        if not texto:
            return []
        filtros: list[ColumnElement[bool]] = [SnomedConcepto.termino.ilike(f"%{texto}%")]
        palabras = [p for p in re.findall(r"\w+", texto) if len(p) > 1]
        if palabras:
            consulta = " & ".join(f"{p}:*" for p in palabras)
            filtros.append(
                func.to_tsvector("spanish", SnomedConcepto.termino).op("@@")(
                    func.to_tsquery("spanish", consulta)
                )
            )
        if texto.isdigit():
            filtros.append(SnomedConcepto.concept_id == int(texto))
        filas = await self._session.scalars(
            select(SnomedConcepto).where(or_(*filtros)).order_by(SnomedConcepto.termino).limit(limite)
        )
        return [ConceptoSnomed(c.concept_id, c.termino) for c in filas]


class CuponesMock:
    """Cupones sin red: códigos hexadecimales de 8 caracteres, como los de la API real.

    No guarda estado: las reglas de la API (un Cupón por Paciente, vencimiento a 30 días) las simulan
    los tests con adaptadores propios cuando hace falta."""

    async def generar(self, *, gerente_id: int, descuento_pct: int, cantidad: int) -> list[CuponExterno]:
        return [CuponExterno(secrets.token_hex(4)) for _ in range(cantidad)]

    async def asignar_a_medico(self, *, gerente_id: int, medico_id: int, codigo: str) -> None:
        return None

    async def asignar_a_paciente(self, *, medico_id: int, paciente_id: int, codigo: str) -> None:
        return None

    async def canjear(self, *, paciente_id: int, codigo: str) -> None:
        return None

    async def fue_canjeado(self, *, codigo: str) -> bool:
        return False


class FedexMock:
    async def programar_retiro(self, *, fecha_hora: datetime, lugar: str) -> RetiroFedex:
        id_retiro = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{fecha_hora.isoformat()}|{lugar}"))
        return RetiroFedex(id=id_retiro, url_seguimiento=f"https://fedex.invalid/retiros/{id_retiro}")

    async def consultar_retiro(self, *, retiro_id: str) -> EstadoRetiroFedex:
        return "PROGRAMADO"  # en modo mock la confirmación la hace la tarea `fedex` por hora


class MinisterioSaludMock:
    async def autorizar_lote(self, *, codigo_lote: str, csv: bytes) -> bytes:
        filas = max(0, csv.decode("utf-8").count("\n") - 1)
        numero = _h(codigo_lote) % 10**8
        return generar_pdf(
            "Ministerio de Salud - Autorización de envío",
            [
                f"Autorización N° MS-{numero:08d}",
                f"Lote: {codigo_lote}",
                f"Muestras declaradas: {filas}",
                "Se autoriza el envío de las Muestras biológicas al exterior para secuenciación.",
            ],
        )


def _distancia(a: Punto, b: Punto) -> float:
    return math.hypot(float(a.latitud - b.latitud), float(a.longitud - b.longitud))


class OptimizacionRutasMock:
    """Vecino más cercano desde el origen; empates por id. Determinístico."""

    async def ordenar_paradas(
        self, *, origen: Punto, paradas: list[Parada], destino: Punto | None = None
    ) -> list[int]:
        pendientes = sorted(paradas, key=lambda p: p.id)
        actual, orden = origen, []
        while pendientes:
            siguiente = min(pendientes, key=lambda p: (_distancia(actual, p.punto), p.id))
            orden.append(siguiente.id)
            pendientes.remove(siguiente)
            actual = siguiente.punto
        return orden


_RESPUESTAS: Final = {
    "fabry": "La enfermedad de Fabry es lisosomal y ligada al cromosoma X. Se debe a la falta de la "
    "enzima alfa-galactosidasa A (gen GLA). Puede dar dolor y ardor en manos y pies (acroparestesias), "
    "angioqueratomas en la piel, poca sudoración y, con los años, afectar riñón, corazón y cerebro. "
    "Existen terapia de reemplazo enzimático y, para algunas variantes, una chaperona oral.",
    "pompe": "La enfermedad de Pompe se debe a la falta de la enzima alfa-glucosidasa ácida (gen GAA) y se "
    "hereda de forma autosómica recesiva. En bebés suele dar hipotonía, agrandamiento del corazón y "
    "dificultad para alimentarse; en formas tardías, debilidad muscular y problemas respiratorios. "
    "Se trata con terapia de reemplazo enzimático; en menores de 4 meses el Estudio es Urgente.",
    "mps": "La MPS 1 (mucopolisacaridosis tipo 1) se debe a la falta de la enzima alfa-L-iduronidasa (gen "
    "IDUA). Puede dar rasgos faciales toscos, opacidad de córnea, alteraciones óseas, rigidez articular, "
    "hernias y agrandamiento de hígado y bazo. Hay terapia de reemplazo enzimático y, en la forma grave, "
    "trasplante de células madre hematopoyéticas.",
    "gaucher": "La enfermedad de Gaucher se debe a la falta de la enzima glucocerebrosidasa (gen GBA1). Lo "
    "más frecuente es el agrandamiento del bazo y del hígado, plaquetas bajas, anemia, cansancio y dolor "
    "óseo. Se trata con terapia de reemplazo enzimático o de reducción de sustrato.",
    "asmd": "La ASMD (deficiencia de esfingomielinasa ácida, antes llamada Niemann-Pick A/B) se debe a "
    "variantes en el gen SMPD1. Puede dar agrandamiento de hígado y bazo, enfermedad pulmonar intersticial, "
    "alteración de los lípidos en sangre y retraso del crecimiento. Existe terapia de reemplazo enzimático.",
    "exoma": "El exoma clínico secuencia las regiones de tu ADN que codifican proteínas. En LisoGen se "
    "analizan los genes que indicó tu Médico Tratante para las cinco Patologías lisosomales.",
    "turno": "Podés Sacar Turno cuando tu Estudio está Pagado o Autorizado. Los Turnos son de 15 minutos, de "
    "lunes a viernes de 9 a 18, en cualquiera de los Centros de Extracción del mapa.",
    "resultado": "Cuando el Resultado está listo te avisamos por mail y lo ves en Mis Estudios. Tu Médico "
    "Tratante también lo recibe para explicártelo.",
}
_ALIAS: Final = {"mps 1": "mps", "mucopolisacaridosis": "mps", "niemann": "asmd", "esfingomielinasa": "asmd"}


class ChatbotMock:
    """Responde sólo sobre las cinco Patologías y el proceso del Estudio. No deriva a una persona (E14)."""

    async def responder(self, *, pregunta: str, conversacion_id: str | None = None) -> RespuestaChat:
        p = _normalizar(pregunta)
        claves = [k for k in _RESPUESTAS if k in p] + [v for a, v in _ALIAS.items() if a in p]
        tipo = "respuesta"
        if claves:
            vistas = list(dict.fromkeys(claves))
            texto = " ".join(_RESPUESTAS[k] for k in vistas[:2])
        else:
            tipo = "fuera_de_alcance"
            texto = (
                "Puedo responder dudas sobre las cinco Patologías que estudia LisoGen: Fabry, Pompe, MPS 1, "
                "Gaucher y ASMD, y sobre cómo sigue tu Estudio. Probá preguntarme, por ejemplo, "
                '"¿qué es la enfermedad de Gaucher?".'
            )
        aviso = "Esta información es general y no reemplaza la consulta con tu Médico Tratante."
        return RespuestaChat(
            respuesta=f"{texto}\n\n{aviso}",
            conversacion_id=conversacion_id or f"mock-{uuid.uuid4()}",
            tipo=tipo,
        )


_CDSS_CATALOGO: Final[tuple[PatologiaCdss, ...]] = (
    PatologiaCdss(
        codigo="FABRY",
        nombre="Enfermedad de Fabry",
        sintomas=(
            SintomaCdss("79256006", "Acroparestesia", True),
            SintomaCdss("247398009", "Dolor neuropático", True),
            SintomaCdss("254788004", "Angioqueratoma cutáneo", False),
            SintomaCdss("45004005", "Hipohidrosis", False),
            SintomaCdss("420805002", "Córnea verticilata", False),
            SintomaCdss("29738008", "Proteinuria", False),
            SintomaCdss("21522001", "Dolor abdominal", False),
            SintomaCdss("60862001", "Tinnitus", False),
        ),
    ),
    PatologiaCdss(
        codigo="POMPE",
        nombre="Enfermedad de Pompe",
        sintomas=(
            SintomaCdss("398152000", "Hipotonía", True),
            SintomaCdss("8186001", "Cardiomegalia", False),
            SintomaCdss("25273001", "Macroglosia", False),
            SintomaCdss("80515008", "Hepatomegalia", False),
            SintomaCdss("409623005", "Insuficiencia respiratoria", False),
            SintomaCdss("299698007", "Dificultad para alimentarse", False),
            SintomaCdss("26544005", "Debilidad muscular", False),
        ),
    ),
    PatologiaCdss(
        codigo="MPS1",
        nombre="Mucopolisacaridosis tipo I (MPS 1)",
        sintomas=(
            SintomaCdss("254069004", "Disostosis múltiple", True),
            SintomaCdss("248185005", "Facies tosca", False),
            SintomaCdss("64634000", "Opacidad corneal", False),
            SintomaCdss("80515008", "Hepatomegalia", False),
            SintomaCdss("16294009", "Esplenomegalia", False),
            SintomaCdss("396347007", "Hernia umbilical", False),
            SintomaCdss("84445001", "Rigidez articular", False),
            SintomaCdss("414564002", "Cifosis", False),
            SintomaCdss("15188001", "Hipoacusia", False),
        ),
    ),
    PatologiaCdss(
        codigo="GAUCHER",
        nombre="Enfermedad de Gaucher",
        sintomas=(
            SintomaCdss("16294009", "Esplenomegalia", True),
            SintomaCdss("80515008", "Hepatomegalia", False),
            SintomaCdss("302215000", "Trombocitopenia", False),
            SintomaCdss("271737000", "Anemia", False),
            SintomaCdss("12584003", "Dolor óseo", False),
            SintomaCdss("312894000", "Osteopenia", False),
            SintomaCdss("84229001", "Fatiga", False),
        ),
    ),
    PatologiaCdss(
        codigo="ASMD",
        nombre="Deficiencia de esfingomielinasa ácida (ASMD)",
        sintomas=(
            SintomaCdss("36760000", "Hepatoesplenomegalia", True),
            SintomaCdss("233703007", "Enfermedad pulmonar intersticial", False),
            SintomaCdss("302215000", "Trombocitopenia", False),
            SintomaCdss("370992007", "Dislipidemia", False),
            SintomaCdss("54840006", "Retraso del crecimiento", False),
            SintomaCdss("49473001", "Mancha rojo cereza macular", False),
        ),
    ),
)

_CDSS_ESTRATEGIAS: Final[tuple[EstrategiaInfoCdss, ...]] = (
    EstrategiaInfoCdss(
        codigo="MAYOR_CANTIDAD_SINTOMAS",
        descripcion="Gana la patología con mayor cantidad de síntomas coincidentes en común.",
    ),
    EstrategiaInfoCdss(
        codigo="MAYOR_CANTIDAD_CARDINALES",
        descripcion="Gana la patología con mayor cantidad de síntomas cardinales en común.",
    ),
    EstrategiaInfoCdss(
        codigo="MENOR_DIFERENCIA",
        descripcion="Gana la patología a la que le faltan menos síntomas por cubrir.",
    ),
)


class CdssMock:
    """Adaptador simulado del CDSS (Módulo 4) con catálogo fijo y las 3 estrategias."""

    def __init__(self, estrategia: EstrategiaCdss = "MAYOR_CANTIDAD_CARDINALES") -> None:
        self._estrategia: EstrategiaCdss = estrategia
        self._cliente = "LisoGen (modo mock)"

    async def diagnosticar(self, *, sintomas: list[str]) -> DiagnosticoCdss:
        presentes = set(sintomas)
        candidatas: list[tuple[PatologiaCdss, int, int, int, int]] = []
        for p in _CDSS_CATALOGO:
            cardinales = sum(1 for s in p.sintomas if s.es_cardinal and s.snomed_codigo in presentes)
            if cardinales < 1:
                continue
            totales = sum(1 for s in p.sintomas if s.snomed_codigo in presentes)
            faltantes = len(p.sintomas) - totales
            if self._estrategia == "MAYOR_CANTIDAD_SINTOMAS":
                puntaje = totales
            elif self._estrategia == "MAYOR_CANTIDAD_CARDINALES":
                puntaje = cardinales
            else:
                puntaje = faltantes
            candidatas.append((p, puntaje, cardinales, totales, faltantes))

        if not candidatas:
            return DiagnosticoCdss(
                compatible=False,
                estrategia=self._estrategia,
                patologias=(),
                ranking=(),
                mensaje="no compatible con patologías lisosomales",
            )

        if self._estrategia == "MENOR_DIFERENCIA":
            candidatas.sort(key=lambda item: (item[1], -item[2], -item[3], item[0].codigo))
        elif self._estrategia == "MAYOR_CANTIDAD_CARDINALES":
            candidatas.sort(key=lambda item: (-item[1], -item[3], item[4], item[0].codigo))
        else:
            candidatas.sort(key=lambda item: (-item[1], -item[2], item[4], item[0].codigo))

        mejor_puntaje = candidatas[0][1]
        sugeridas = tuple(
            PatologiaSugeridaCdss(codigo=p.codigo, nombre=p.nombre)
            for p, puntaje, _, _, _ in candidatas
            if puntaje == mejor_puntaje
        )
        ranking = tuple(
            PuestoRankingCdss(
                codigo=p.codigo,
                puntaje=puntaje,
                cardinales_coincidentes=cardinales,
                sintomas_coincidentes=totales,
            )
            for p, puntaje, cardinales, totales, _ in candidatas[:3]
        )
        return DiagnosticoCdss(
            compatible=True,
            estrategia=self._estrategia,
            patologias=sugeridas,
            ranking=ranking,
            mensaje=None,
        )

    async def patologias(self) -> list[PatologiaCdss]:
        return list(_CDSS_CATALOGO)

    async def estrategias(self) -> list[EstrategiaInfoCdss]:
        return list(_CDSS_ESTRATEGIAS)

    async def configuracion(self) -> ConfiguracionCdss:
        return ConfiguracionCdss(cliente=self._cliente, estrategia=self._estrategia)

    async def cambiar_estrategia(self, *, estrategia: EstrategiaCdss) -> ConfiguracionCdss:
        self._estrategia = estrategia
        return ConfiguracionCdss(cliente=self._cliente, estrategia=self._estrategia)

    async def salud(self) -> SaludCdss:
        return SaludCdss(disponible=True, status="ok", db="ok", detalle="Modo simulado (mock)")
