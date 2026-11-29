"""Auditoría (DECISIONES D5): junta en una sola lista los cambios de estado de Estudios, Muestras y Lotes
y los cambios del Paciente, con quién y cuándo. Cada rol ve sólo lo que ya puede ver:

- Gerente Médico y Administrativo: todo, y además las consultas (VER_FICHA, VER_RESULTADO…).
- Médico Tratante: los Estudios y Muestras de los que es tratante y los Pacientes a su cargo.
- Paciente: sus Estudios, sus Muestras y sus propios datos.
- Bioinformático y Transportista: lo que hicieron ellos.

El tiempo que pasa algo en cada estado sale de restar las fechas de dos filas seguidas del mismo
Estudio, Muestra o Lote (para el tablero)."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Final

from sqlalchemy import ColumnElement, Select, and_, false, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import RolUsuario
from app.domain.estados import etiqueta, etiqueta_lote, etiqueta_muestra
from app.domain.reglas import TZ_AR
from app.models import (
    AuditoriaAcceso,
    Estudio,
    EstudioEstadoHistorial,
    Lote,
    LoteEstadoHistorial,
    Muestra,
    MuestraEstadoHistorial,
    Paciente,
    Resultado,
    Usuario,
)
from app.schemas.comun import CampoCambiado, EntidadAuditada, EventoAuditoria, MuestraHistorial

LIMITE_MAXIMO: Final = 500

ACCIONES: Final[dict[str, str]] = {
    "ALTA_PACIENTE": "Alta del Paciente",
    "EDITAR_PACIENTE": "Modificó datos del Paciente",
    "CARGAR_FAMILIOGRAMA": "Cargó el Familiograma",
    "VINCULAR_FAMILIA": "Vinculó a una familia",
    "VER_FICHA": "Consultó la ficha",
    "VER_ESTUDIO": "Consultó el Estudio",
    "VER_RESULTADO": "Consultó el Resultado",
    "VER_HISTORIAL_FAMILIA": "Consultó el historial de la familia",
}

CAMPOS_PACIENTE: Final[dict[str, str]] = {
    "nombre": "Nombre",
    "apellido": "Apellido",
    "telefono": "Teléfono",
    "email_contacto": "Mail de contacto",
    "obra_social": "Obra Social",
    "nro_afiliado": "N.º de afiliado",
    "resumen_historia_clinica": "Resumen de historia clínica",
    "familia_codigo": "Número de familia",
}

_ROLES: Final[dict[RolUsuario, str]] = {
    RolUsuario.MEDICO_TRATANTE: "Médico Tratante",
    RolUsuario.PACIENTE: "Paciente",
    RolUsuario.ADMINISTRATIVO: "Administrativo",
    RolUsuario.BIOINFORMATICO: "Bioinformático",
    RolUsuario.GERENTE_MEDICO: "Gerente Médico",
    RolUsuario.TRANSPORTISTA: "Transportista",
}

VEN_TODO: Final = frozenset({RolUsuario.GERENTE_MEDICO, RolUsuario.ADMINISTRATIVO})


def actor(u: Usuario | None) -> str:
    return "Sistema" if u is None else f"{u.nombre_completo} ({_ROLES[u.rol]})"


def _flecha(anterior: str | None, nuevo: str) -> str:
    return f"{anterior} → {nuevo}" if anterior else f"Inicio: {nuevo}"


def _cambios(detalle: dict[str, Any] | None) -> list[CampoCambiado]:
    return [
        CampoCambiado(
            campo=c["campo"],
            etiqueta=CAMPOS_PACIENTE.get(c["campo"], c["campo"]),
            antes=c.get("antes"),
            despues=c.get("despues"),
        )
        for c in (detalle or {}).get("cambios", [])
    ]


def _descripcion_auditoria(accion: str, cambios: list[CampoCambiado], detalle: dict[str, Any] | None) -> str:
    texto = ACCIONES.get(accion, accion.replace("_", " ").capitalize())
    if cambios:
        return f"{texto}: {', '.join(c.etiqueta.lower() for c in cambios)}"
    if detalle and detalle.get("texto"):
        return f"{texto}: {detalle['texto']}"
    return texto


@dataclass(frozen=True)
class Filtros:
    entidades: frozenset[str] = frozenset({"ESTUDIO", "MUESTRA", "LOTE", "PACIENTE"})
    desde: date | None = None
    hasta: date | None = None
    incluir_consultas: bool = False
    estudio_id: int | None = None
    paciente_id: int | None = None
    limite: int = 200


def _rango(columna: Any, f: Filtros) -> list[ColumnElement[bool]]:
    """Días completos en hora de Argentina."""
    condiciones = []
    if f.desde:
        condiciones.append(columna >= datetime.combine(f.desde, time.min, tzinfo=TZ_AR))
    if f.hasta:
        condiciones.append(columna < datetime.combine(f.hasta + timedelta(days=1), time.min, tzinfo=TZ_AR))
    return condiciones


@dataclass(frozen=True)
class _Alcance:
    """Condiciones SQL de lo que puede ver el usuario, por tipo de fila."""

    estudio: ColumnElement[bool]  # sobre Estudio (para Estudios y Muestras)
    paciente: ColumnElement[bool]  # sobre Paciente
    lotes: bool
    solo_propio: bool  # sólo lo que hizo él (Bioinformático, Transportista)
    consultas: bool


async def _alcance(session: AsyncSession, u: Usuario) -> _Alcance:
    if u.rol in VEN_TODO:
        return _Alcance(true(), true(), lotes=True, solo_propio=False, consultas=True)
    if u.rol == RolUsuario.MEDICO_TRATANTE:
        estudios_mios = select(Estudio.paciente_id).where(Estudio.medico_tratante_id == u.id)
        return _Alcance(
            Estudio.medico_tratante_id == u.id,
            or_(Paciente.medico_alta_id == u.id, Paciente.id.in_(estudios_mios)),
            lotes=False,
            solo_propio=False,
            consultas=False,
        )
    if u.rol == RolUsuario.PACIENTE:
        pid = await session.scalar(select(Paciente.id).where(Paciente.usuario_id == u.id))
        if pid is None:
            return _Alcance(false(), false(), lotes=False, solo_propio=False, consultas=False)
        return _Alcance(
            Estudio.paciente_id == pid, Paciente.id == pid, lotes=False, solo_propio=False, consultas=False
        )
    return _Alcance(true(), true(), lotes=True, solo_propio=True, consultas=False)


def _filtros_estudio(f: Filtros) -> list[ColumnElement[bool]]:
    condiciones = []
    if f.estudio_id is not None:
        condiciones.append(Estudio.id == f.estudio_id)
    if f.paciente_id is not None:
        condiciones.append(Estudio.paciente_id == f.paciente_id)
    return condiciones


async def _de_estudios(session: AsyncSession, a: _Alcance, u: Usuario, f: Filtros) -> list[EventoAuditoria]:
    h = EstudioEstadoHistorial
    q: Select[Any] = (
        select(h, Estudio.codigo, Estudio.paciente_id, Usuario)
        .join(Estudio, Estudio.id == h.estudio_id)
        .outerjoin(Usuario, Usuario.id == h.usuario_id)
        .where(a.estudio, *_filtros_estudio(f), *_rango(h.created_at, f))
    )
    if a.solo_propio:
        q = q.where(h.usuario_id == u.id)
    filas = await session.execute(q.order_by(h.created_at.desc(), h.id.desc()).limit(f.limite))
    return [
        EventoAuditoria(
            clave=f"estudio-{fila.id}",
            fecha=fila.created_at,
            entidad="ESTUDIO",
            entidad_id=fila.estudio_id,
            referencia=codigo,
            estudio_id=fila.estudio_id,
            paciente_id=paciente_id,
            accion="CAMBIO_ESTADO",
            descripcion=_flecha(
                etiqueta(fila.estado_anterior) if fila.estado_anterior else None, etiqueta(fila.estado_nuevo)
            ),
            estado_anterior=fila.estado_anterior.value if fila.estado_anterior else None,
            estado_nuevo=fila.estado_nuevo.value,
            motivo=fila.motivo,
            usuario=actor(usr),
            usuario_id=fila.usuario_id,
        )
        for fila, codigo, paciente_id, usr in filas
    ]


def _evento_muestra(
    fila: MuestraEstadoHistorial,
    nro: int,
    codigo: str,
    estudio_id: int,
    paciente_id: int,
    usr: Usuario | None,
) -> EventoAuditoria:
    return EventoAuditoria(
        clave=f"muestra-{fila.id}",
        fecha=fila.created_at,
        entidad="MUESTRA",
        entidad_id=fila.muestra_id,
        referencia=f"Muestra {nro} · {codigo}",
        estudio_id=estudio_id,
        paciente_id=paciente_id,
        accion="CAMBIO_ESTADO",
        descripcion=_flecha(
            etiqueta_muestra(fila.estado_anterior) if fila.estado_anterior else None,
            etiqueta_muestra(fila.estado_nuevo),
        ),
        estado_anterior=fila.estado_anterior.value if fila.estado_anterior else None,
        estado_nuevo=fila.estado_nuevo.value,
        motivo=fila.motivo,
        usuario=actor(usr),
        usuario_id=fila.usuario_id,
    )


def _consulta_muestras() -> Select[Any]:
    h = MuestraEstadoHistorial
    return (
        select(h, Muestra.nro_extraccion, Estudio.codigo, Estudio.id, Estudio.paciente_id, Usuario)
        .join(Muestra, Muestra.id == h.muestra_id)
        .join(Estudio, Estudio.id == Muestra.estudio_id)
        .outerjoin(Usuario, Usuario.id == h.usuario_id)
    )


async def _de_muestras(session: AsyncSession, a: _Alcance, u: Usuario, f: Filtros) -> list[EventoAuditoria]:
    h = MuestraEstadoHistorial
    q = _consulta_muestras().where(a.estudio, *_filtros_estudio(f), *_rango(h.created_at, f))
    if a.solo_propio:
        q = q.where(h.usuario_id == u.id)
    filas = await session.execute(q.order_by(h.created_at.desc(), h.id.desc()).limit(f.limite))
    return [_evento_muestra(*fila) for fila in filas]


async def _de_lotes(session: AsyncSession, a: _Alcance, u: Usuario, f: Filtros) -> list[EventoAuditoria]:
    if not a.lotes or f.estudio_id is not None or f.paciente_id is not None:
        return []
    h = LoteEstadoHistorial
    q: Select[Any] = (
        select(h, Lote.codigo, Usuario)
        .join(Lote, Lote.id == h.lote_id)
        .outerjoin(Usuario, Usuario.id == h.usuario_id)
        .where(*_rango(h.created_at, f))
    )
    if a.solo_propio:
        q = q.where(h.usuario_id == u.id)
    filas = await session.execute(q.order_by(h.created_at.desc(), h.id.desc()).limit(f.limite))
    return [
        EventoAuditoria(
            clave=f"lote-{fila.id}",
            fecha=fila.created_at,
            entidad="LOTE",
            entidad_id=fila.lote_id,
            referencia=codigo,
            accion="CAMBIO_ESTADO",
            descripcion=_flecha(
                etiqueta_lote(fila.estado_anterior) if fila.estado_anterior else None,
                etiqueta_lote(fila.estado_nuevo),
            ),
            estado_anterior=fila.estado_anterior.value if fila.estado_anterior else None,
            estado_nuevo=fila.estado_nuevo.value,
            motivo=fila.motivo,
            usuario=actor(usr),
            usuario_id=fila.usuario_id,
        )
        for fila, codigo, usr in filas
    ]


def _evento_auditoria(
    fila: AuditoriaAcceso,
    entidad: EntidadAuditada,
    referencia: str,
    estudio_id: int | None,
    paciente_id: int | None,
    usr: Usuario | None,
) -> EventoAuditoria:
    cambios = _cambios(fila.detalle)
    return EventoAuditoria(
        clave=f"auditoria-{fila.id}",
        fecha=fila.created_at,
        entidad=entidad,
        entidad_id=fila.entidad_id,
        referencia=referencia,
        estudio_id=estudio_id,
        paciente_id=paciente_id,
        accion=fila.accion,
        descripcion=_descripcion_auditoria(fila.accion, cambios, fila.detalle),
        cambios=cambios,
        usuario=actor(usr),
        usuario_id=fila.usuario_id,
        es_consulta=fila.accion.startswith("VER_"),
    )


async def _de_pacientes(
    session: AsyncSession, a: _Alcance, u: Usuario, f: Filtros, *, consultas: bool
) -> list[EventoAuditoria]:
    q: Select[Any] = (
        select(AuditoriaAcceso, Paciente, Usuario)
        .join(
            Paciente, and_(AuditoriaAcceso.entidad == "paciente", Paciente.id == AuditoriaAcceso.entidad_id)
        )
        .outerjoin(Usuario, Usuario.id == AuditoriaAcceso.usuario_id)
        .where(a.paciente, *_rango(AuditoriaAcceso.created_at, f))
    )
    if not consultas:
        q = q.where(AuditoriaAcceso.accion.not_like("VER\\_%"))
    if a.solo_propio:
        q = q.where(AuditoriaAcceso.usuario_id == u.id)
    if f.paciente_id is not None:
        q = q.where(Paciente.id == f.paciente_id)
    if f.estudio_id is not None:
        return []
    filas = await session.execute(
        q.order_by(AuditoriaAcceso.created_at.desc(), AuditoriaAcceso.id.desc()).limit(f.limite)
    )
    return [
        _evento_auditoria(fila, "PACIENTE", f"{p.nombre_completo} · {p.familia_codigo}", None, p.id, usr)
        for fila, p, usr in filas
    ]


async def _consultas_de_estudios(session: AsyncSession, f: Filtros) -> list[EventoAuditoria]:
    """VER_ESTUDIO y VER_RESULTADO (sólo Gerente y Administrativo, con `incluir_consultas`)."""
    base = (
        select(AuditoriaAcceso, Estudio, Usuario)
        .outerjoin(Usuario, Usuario.id == AuditoriaAcceso.usuario_id)
        .where(*_rango(AuditoriaAcceso.created_at, f), *_filtros_estudio(f))
    )
    de_estudio = base.join(
        Estudio, and_(AuditoriaAcceso.entidad == "estudio", Estudio.id == AuditoriaAcceso.entidad_id)
    )
    de_resultado = base.join(
        Resultado, and_(AuditoriaAcceso.entidad == "resultado", Resultado.id == AuditoriaAcceso.entidad_id)
    ).join(Estudio, Estudio.id == Resultado.estudio_id)
    eventos_: list[EventoAuditoria] = []
    for q in (de_estudio, de_resultado):
        filas = await session.execute(
            q.order_by(AuditoriaAcceso.created_at.desc(), AuditoriaAcceso.id.desc()).limit(f.limite)
        )
        eventos_ += [
            _evento_auditoria(fila, "ESTUDIO", e.codigo, e.id, e.paciente_id, usr) for fila, e, usr in filas
        ]
    return eventos_


def _orden(e: EventoAuditoria) -> tuple[datetime, str, int]:
    """Por fecha; dentro de la misma transacción (misma fecha), por tabla e id numérico."""
    tabla, _, numero = e.clave.rpartition("-")
    return e.fecha, tabla, int(numero)


async def eventos(session: AsyncSession, usuario: Usuario, f: Filtros) -> list[EventoAuditoria]:
    """Vista Auditoría: más reciente primero, hasta `f.limite` filas (máximo 500)."""
    f = Filtros(**{**f.__dict__, "limite": max(1, min(f.limite, LIMITE_MAXIMO))})
    a = await _alcance(session, usuario)
    consultas = f.incluir_consultas and a.consultas
    todos: list[EventoAuditoria] = []
    if "ESTUDIO" in f.entidades:
        todos += await _de_estudios(session, a, usuario, f)
        if consultas:
            todos += await _consultas_de_estudios(session, f)
    if "MUESTRA" in f.entidades:
        todos += await _de_muestras(session, a, usuario, f)
    if "LOTE" in f.entidades:
        todos += await _de_lotes(session, a, usuario, f)
    if "PACIENTE" in f.entidades:
        todos += await _de_pacientes(session, a, usuario, f, consultas=consultas)
    todos.sort(key=_orden, reverse=True)
    return todos[: f.limite]


async def cambios_del_paciente(session: AsyncSession, paciente_id: int) -> list[EventoAuditoria]:
    """Alta y modificaciones de un Paciente (sin las consultas), para su ficha."""
    filas = await session.execute(
        select(AuditoriaAcceso, Paciente, Usuario)
        .join(Paciente, Paciente.id == AuditoriaAcceso.entidad_id)
        .outerjoin(Usuario, Usuario.id == AuditoriaAcceso.usuario_id)
        .where(
            AuditoriaAcceso.entidad == "paciente",
            AuditoriaAcceso.entidad_id == paciente_id,
            AuditoriaAcceso.accion.not_like("VER\\_%"),
        )
        .order_by(AuditoriaAcceso.created_at.desc(), AuditoriaAcceso.id.desc())
    )
    return [
        _evento_auditoria(fila, "PACIENTE", f"{p.nombre_completo} · {p.familia_codigo}", None, p.id, usr)
        for fila, p, usr in filas
    ]


async def muestras_con_historial(session: AsyncSession, estudio: Estudio) -> list[MuestraHistorial]:
    """Cada extracción del Estudio con su historial, la más reciente primero."""
    muestras = list(
        await session.scalars(
            select(Muestra).where(Muestra.estudio_id == estudio.id).order_by(Muestra.nro_extraccion.desc())
        )
    )
    if not muestras:
        return []
    h = MuestraEstadoHistorial
    filas = await session.execute(
        _consulta_muestras()
        .where(Muestra.estudio_id == estudio.id)
        .order_by(h.created_at.desc(), h.id.desc())
    )
    por_muestra: dict[int, list[EventoAuditoria]] = {m.id: [] for m in muestras}
    for fila in filas:
        por_muestra[fila[0].muestra_id].append(_evento_muestra(*fila))
    return [
        MuestraHistorial(
            id=m.id,
            nro_extraccion=m.nro_extraccion,
            estado=m.estado,
            estado_etiqueta=etiqueta_muestra(m.estado),
            historial=por_muestra[m.id],
        )
        for m in muestras
    ]
