"""E30 Dar de alta Patología, E31 Modificar Patología."""

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.domain.errores import Conflicto, ErrorNegocio, NoEncontrado
from app.integrations.apigen_api import CODIGOS_PATOLOGIA, ApigenNoDisponible
from app.integrations.registro import Integraciones
from app.models import Gen, Patologia, PatologiaGen, PatologiaSintomaSecundario, SnomedConcepto
from app.models.patologia import AltaPatologiaApigen
from app.schemas.comun import Concepto
from app.schemas.roles import PatologiaApigenAlta, PatologiaEntrada, PatologiaSalida
from app.services.comun import ahora
from app.services.estudios import _guardar_genes


async def listar(session: AsyncSession) -> list[PatologiaSalida]:
    patologias = list(await session.scalars(select(Patologia).order_by(Patologia.nombre)))
    conceptos = {c.concept_id: c.termino for c in await session.scalars(select(SnomedConcepto))}
    genes: dict[int, list[str]] = {}
    for pid, simbolo in await session.execute(
        select(PatologiaGen.patologia_id, Gen.simbolo)
        .join(Gen, Gen.id == PatologiaGen.gen_id)
        .order_by(Gen.simbolo)
    ):
        genes.setdefault(pid, []).append(simbolo)

    def concepto(cid: int) -> Concepto:
        return Concepto(concept_id=cid, termino=conceptos.get(cid, str(cid)))

    return [
        PatologiaSalida(
            id=p.id,
            nombre=p.nombre,
            es_pompe=p.es_pompe,
            sintoma_cardinal=concepto(p.sintoma_cardinal_id),
            secundarios=sorted((concepto(s.concept_id) for s in p.secundarios), key=lambda c: c.termino),
            genes=genes.get(p.id, []),
        )
        for p in patologias
    ]


async def _validar(
    session: AsyncSession, datos: PatologiaEntrada, excluir_id: int | None = None
) -> list[int]:
    secundarios = sorted(set(datos.secundarios_ids))
    if datos.sintoma_cardinal_id in secundarios:
        raise ErrorNegocio("SINTOMA_REPETIDO", "El síntoma cardinal no puede ser también secundario.")
    if len(secundarios) < 2:
        raise ErrorNegocio("SECUNDARIOS_INSUFICIENTES", "Elegí al menos dos síntomas secundarios distintos.")
    todos = {datos.sintoma_cardinal_id, *secundarios}
    conocidos = set(
        await session.scalars(select(SnomedConcepto.concept_id).where(SnomedConcepto.concept_id.in_(todos)))
    )
    if conocidos != todos:
        raise ErrorNegocio("SINTOMA_DESCONOCIDO", "Algún síntoma no está en el catálogo SNOMED.")
    repetida = await session.scalar(
        select(Patologia.id).where(
            func.lower(Patologia.nombre) == datos.nombre.lower(), Patologia.id != (excluir_id or 0)
        )
    )
    if repetida is not None:
        raise Conflicto("PATOLOGIA_EXISTENTE", "Ya existe una Patología con ese nombre.")
    return secundarios


async def _bloquear_nombre(session: AsyncSession, nombre: str) -> str:
    normalizado = await session.scalar(select(func.lower(nombre)))
    assert normalizado is not None
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"patologia:{normalizado}"))))
    return normalizado


async def dar_de_alta(
    session: AsyncSession, ints: Integraciones, datos: PatologiaApigenAlta
) -> Patologia:
    settings = get_settings()
    grupo = settings.apigen_grupo_id.strip()
    if not grupo:
        if settings.apigen_modo == "api":
            raise ErrorNegocio("APIGEN_GRUPO_NO_CONFIGURADO", "Falta configurar APIGEN_GRUPO_ID.", 503)
        grupo = "lisogen-mock"

    codigo = datos.apigen_codigo
    pedido = datos.model_dump(mode="json")
    pedido["genes"] = sorted(set(datos.genes))
    pedido["secundarios_ids"] = sorted(set(datos.secundarios_ids))
    codigo_ocupado = Conflicto("CODIGO_APIGEN_EXISTENTE", f"El código Apigen {codigo} ya está reservado.")
    reserva = await session.get(AltaPatologiaApigen, codigo)
    if reserva is None:
        if codigo in CODIGOS_PATOLOGIA.values():
            raise codigo_ocupado
        # Luego de tomar el lock, otro request puede haber reservado exactamente el mismo pedido.
        nombre = await _bloquear_nombre(session, datos.nombre)
        reserva = await session.get(AltaPatologiaApigen, codigo)
        if reserva is None:
            await _validar(session, datos)
            creada = await session.scalar(
                insert(AltaPatologiaApigen)
                .values(codigo=codigo, grupo_id=grupo, pedido=pedido, nombre_pendiente=nombre)
                .on_conflict_do_nothing()
                .returning(AltaPatologiaApigen.codigo)
            )
            if creada is not None:
                # El rollback del alta local nunca libera un código que Apigen pudo haber recibido.
                await session.commit()

    reserva = await session.get(
        AltaPatologiaApigen, codigo, with_for_update=True, populate_existing=True
    )
    if reserva is None:
        raise Conflicto("PATOLOGIA_PENDIENTE", "Ese nombre tiene un alta pendiente en Apigen.")
    if reserva.grupo_id != grupo or reserva.pedido != pedido:
        raise codigo_ocupado
    if reserva.patologia_id is not None:
        vinculada = await session.get(Patologia, reserva.patologia_id)
        assert vinculada is not None
        return vinculada
    if await session.scalar(select(Patologia.id).where(Patologia.apigen_codigo == codigo)) is not None:
        raise codigo_ocupado

    secundarios = await _validar(session, datos)
    simbolos = pedido["genes"]
    try:
        await ints.bioinformatica.alta_patologia(
            grupo_id=grupo, codigo=codigo, nombre=datos.nombre, genes=simbolos, herencia=datos.herencia
        )
    except ApigenNoDisponible as exc:
        raise ErrorNegocio(
            exc.code,
            f"No se pudo confirmar el alta de {codigo} en Apigen. Reintentá con los mismos datos.",
            502,
        ) from exc

    patologia = Patologia(
        nombre=datos.nombre,
        sintoma_cardinal_id=datos.sintoma_cardinal_id,
        es_pompe=datos.es_pompe,
        apigen_codigo=codigo,
        apigen_grupo_id=grupo,
    )
    patologia.secundarios = [PatologiaSintomaSecundario(concept_id=c) for c in secundarios]
    session.add(patologia)
    await session.flush()
    genes = await _guardar_genes(session, set(simbolos))
    session.add_all(PatologiaGen(patologia_id=patologia.id, gen_id=g.id) for g in genes.values())
    reserva.patologia_id = patologia.id
    reserva.nombre_pendiente = None
    await session.flush()
    return patologia


async def modificar(session: AsyncSession, patologia_id: int, datos: PatologiaEntrada) -> Patologia:
    """E31: los cambios valen para las próximas altas de Paciente (Validar Diagnóstico)."""
    patologia = await session.get(Patologia, patologia_id)
    if patologia is None:
        raise NoEncontrado("Patología", "la")
    nombre = await _bloquear_nombre(session, datos.nombre)
    if await session.scalar(
        select(AltaPatologiaApigen.codigo).where(AltaPatologiaApigen.nombre_pendiente == nombre)
    ) is not None:
        raise Conflicto("PATOLOGIA_PENDIENTE", "Ese nombre tiene un alta pendiente en Apigen.")
    secundarios = await _validar(session, datos, excluir_id=patologia.id)
    patologia.nombre = datos.nombre
    patologia.sintoma_cardinal_id = datos.sintoma_cardinal_id
    patologia.es_pompe = datos.es_pompe
    patologia.secundarios = [PatologiaSintomaSecundario(concept_id=c) for c in secundarios]
    patologia.updated_at = ahora()
    await session.flush()
    return patologia
