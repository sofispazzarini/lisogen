"""S43 Compartir la historia clínica: el Paciente le da permiso de lectura a otro Médico.

El permiso dura hasta que el Paciente lo revoca. El Médico con permiso ve sólo el resumen de la historia
clínica y los síntomas (sin DNI ni datos de contacto), y cada lectura queda en la auditoría."""

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import RolUsuario
from app.domain.errores import Conflicto, NoEncontrado, SinPermiso
from app.models import (
    AccesoHistoria,
    Especialidad,
    Estudio,
    Paciente,
    PacienteSintoma,
    ProfesionalEspecialidad,
    ProfesionalMedico,
    SnomedConcepto,
    Usuario,
)
from app.schemas.comun import Concepto
from app.schemas.roles import AccesoSalida, HistoriaCompartida, HistoriaCompartidaResumen, MedicoOpcion
from app.services.comun import ahora, auditar, notificar


def _alta(paciente_id: int) -> Select[tuple[int]]:
    """Médico que dio de alta al Paciente: lo ve sin permiso."""
    return select(Paciente.medico_alta_id).where(Paciente.id == paciente_id)


def _tratantes(paciente_id: int) -> Select[tuple[int]]:
    """Médicos tratantes de sus Estudios: lo ven sin permiso."""
    return select(Estudio.medico_tratante_id).where(Estudio.paciente_id == paciente_id)


def _vigentes(paciente_id: int) -> Select[tuple[int]]:
    """Médicos con un permiso vigente."""
    return select(AccesoHistoria.medico_id).where(
        AccesoHistoria.paciente_id == paciente_id, AccesoHistoria.revocado_at.is_(None)
    )


async def _especialidades(session: AsyncSession, medico_ids: list[int]) -> dict[int, list[str]]:
    if not medico_ids:
        return {}
    filas = await session.execute(
        select(ProfesionalEspecialidad.usuario_id, Especialidad.nombre)
        .join(Especialidad, Especialidad.id == ProfesionalEspecialidad.especialidad_id)
        .where(ProfesionalEspecialidad.usuario_id.in_(medico_ids))
        .order_by(Especialidad.nombre)
    )
    por_medico: dict[int, list[str]] = {}
    for medico_id, nombre in filas:
        por_medico.setdefault(medico_id, []).append(nombre)
    return por_medico


async def medicos_disponibles(session: AsyncSession, paciente: Paciente, q: str | None) -> list[MedicoOpcion]:
    """Médicos a quienes el Paciente puede darles acceso: no están los que ya ven su historia (los que
    lo atienden y los que ya tienen permiso vigente)."""
    consulta = (
        select(Usuario, ProfesionalMedico.matricula)
        .join(ProfesionalMedico, ProfesionalMedico.usuario_id == Usuario.id)
        .where(
            Usuario.rol == RolUsuario.MEDICO_TRATANTE,
            Usuario.activo.is_(True),
            Usuario.id.not_in(_alta(paciente.id)),
            Usuario.id.not_in(_tratantes(paciente.id)),
            Usuario.id.not_in(_vigentes(paciente.id)),
        )
        .order_by(Usuario.apellido, Usuario.nombre)
    )
    texto = (q or "").strip()
    if texto:
        consulta = consulta.where(
            Usuario.nombre.icontains(texto, autoescape=True)
            | Usuario.apellido.icontains(texto, autoescape=True)
            | ProfesionalMedico.matricula.icontains(texto, autoescape=True)
        )
    filas = list((await session.execute(consulta)).all())
    especialidades = await _especialidades(session, [u.id for u, _ in filas])
    return [
        MedicoOpcion(
            id=u.id,
            nombre_completo=u.nombre_completo,
            matricula=matricula,
            especialidades=especialidades.get(u.id, []),
        )
        for u, matricula in filas
    ]


def _salida(acceso: AccesoHistoria, medico: Usuario, matricula: str) -> AccesoSalida:
    return AccesoSalida(
        id=acceso.id,
        medico_id=medico.id,
        medico=medico.nombre_completo,
        matricula=matricula,
        otorgado_at=acceso.otorgado_at,
    )


async def listar_accesos(session: AsyncSession, paciente: Paciente) -> list[AccesoSalida]:
    """Permisos vigentes del Paciente, el más reciente primero."""
    filas = await session.execute(
        select(AccesoHistoria, Usuario, ProfesionalMedico.matricula)
        .join(Usuario, Usuario.id == AccesoHistoria.medico_id)
        .join(ProfesionalMedico, ProfesionalMedico.usuario_id == Usuario.id)
        .where(AccesoHistoria.paciente_id == paciente.id, AccesoHistoria.revocado_at.is_(None))
        .order_by(AccesoHistoria.otorgado_at.desc(), AccesoHistoria.id.desc())
    )
    return [_salida(a, u, m) for a, u, m in filas]


async def otorgar(session: AsyncSession, paciente: Paciente, medico_id: int, ip: str | None) -> AccesoSalida:
    medico = await session.get(Usuario, medico_id)
    if medico is None or medico.rol != RolUsuario.MEDICO_TRATANTE or not medico.activo:
        raise NoEncontrado("Médico")
    ya_lo_atienden = set(await session.scalars(_alta(paciente.id))) | set(
        await session.scalars(_tratantes(paciente.id))
    )
    if medico_id in ya_lo_atienden:
        raise Conflicto("MEDICO_YA_TIENE_ACCESO", "Ese Médico ya atiende tu historia clínica.")
    if medico_id in set(await session.scalars(_vigentes(paciente.id))):
        raise Conflicto("ACCESO_YA_OTORGADO", "Ese Médico ya tiene acceso a tu historia clínica.")
    acceso = AccesoHistoria(paciente_id=paciente.id, medico_id=medico_id)
    session.add(acceso)
    await session.flush()
    await session.refresh(acceso)
    auditar(session, paciente.usuario_id, "OTORGAR_ACCESO_HISTORIA", "paciente", paciente.id, ip)
    # Sin el nombre del Paciente: el aviso también sale por mail.
    await notificar(
        session,
        medico_id,
        "Un Paciente te dio acceso a su historia clínica",
        "Podés verla en «Historias compartidas» de LisoGen.",
    )
    matricula = await session.scalar(
        select(ProfesionalMedico.matricula).where(ProfesionalMedico.usuario_id == medico_id)
    )
    return _salida(acceso, medico, matricula or "")


async def revocar(session: AsyncSession, paciente: Paciente, acceso_id: int, ip: str | None) -> None:
    acceso = await session.get(AccesoHistoria, acceso_id)
    if acceso is None or acceso.paciente_id != paciente.id or acceso.revocado_at is not None:
        raise NoEncontrado("Acceso")
    acceso.revocado_at = ahora()
    auditar(session, paciente.usuario_id, "REVOCAR_ACCESO_HISTORIA", "paciente", paciente.id, ip)


# --- Lado del Médico --------------------------------------------------------------------------


async def compartidas(session: AsyncSession, medico: Usuario) -> list[HistoriaCompartidaResumen]:
    """Historias que los Pacientes le compartieron al Médico y siguen vigentes."""
    filas = await session.execute(
        select(AccesoHistoria, Paciente)
        .join(Paciente, Paciente.id == AccesoHistoria.paciente_id)
        .where(AccesoHistoria.medico_id == medico.id, AccesoHistoria.revocado_at.is_(None))
        .order_by(AccesoHistoria.otorgado_at.desc(), AccesoHistoria.id.desc())
    )
    return [
        HistoriaCompartidaResumen(
            paciente_id=p.id,
            paciente=p.nombre_completo,
            fecha_nacimiento=p.fecha_nacimiento,
            otorgado_at=a.otorgado_at,
        )
        for a, p in filas
    ]


async def ver_compartida(
    session: AsyncSession, medico: Usuario, paciente_id: int, ip: str | None
) -> HistoriaCompartida:
    """Resumen de historia clínica y síntomas, sólo con un permiso vigente. La lectura queda auditada."""
    fila = (
        await session.execute(
            select(AccesoHistoria, Paciente)
            .join(Paciente, Paciente.id == AccesoHistoria.paciente_id)
            .where(
                AccesoHistoria.medico_id == medico.id,
                AccesoHistoria.paciente_id == paciente_id,
                AccesoHistoria.revocado_at.is_(None),
            )
        )
    ).first()
    if fila is None:
        raise SinPermiso("Ese Paciente no te dio acceso a su historia clínica.")
    acceso, paciente = fila
    sintomas = await session.scalars(
        select(SnomedConcepto)
        .join(PacienteSintoma, PacienteSintoma.concept_id == SnomedConcepto.concept_id)
        .where(PacienteSintoma.paciente_id == paciente.id)
        .order_by(SnomedConcepto.termino)
    )
    auditar(session, medico.id, "VER_HISTORIA_COMPARTIDA", "paciente", paciente.id, ip)
    return HistoriaCompartida(
        paciente_id=paciente.id,
        nombre=paciente.nombre,
        apellido=paciente.apellido,
        fecha_nacimiento=paciente.fecha_nacimiento,
        resumen_historia_clinica=paciente.resumen_historia_clinica,
        sintomas=[Concepto(concept_id=c.concept_id, termino=c.termino) for c in sintomas],
        otorgado_at=acceso.otorgado_at,
    )
