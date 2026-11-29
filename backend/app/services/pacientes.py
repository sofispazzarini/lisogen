"""E2 Dar de alta Paciente, E3 Cargar Familiograma, ficha del Paciente."""

import logging
from dataclasses import asdict
from typing import Final

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import security
from app.db import al_confirmar
from app.domain.enums import RolUsuario, TipoArchivo
from app.domain.errores import Conflicto, ErrorNegocio, NoEncontrado, SinPermiso
from app.domain.estados import etiqueta
from app.domain.reglas import es_menor_de_edad, validar_diagnostico
from app.integrations import familiograma_mapeo as mapeo
from app.integrations.ports import Advertencia, ErrorFamiliograma, Familiograma
from app.integrations.registro import Integraciones
from app.models import (
    Archivo,
    DiagnosticoPresuntivo,
    Estudio,
    EstudioPatologia,
    Familiar,
    ObraSocial,
    Paciente,
    PacienteSintoma,
    Patologia,
    Resultado,
    SnomedConcepto,
    Usuario,
)
from app.schemas.comun import Concepto
from app.schemas.roles import (
    AdvertenciaSalida,
    DiagnosticoSalida,
    EstudioFamilia,
    FamiliarEntrada,
    FamiliarSalida,
    HistorialFamilia,
    MiembroFamilia,
    PacienteAlta,
    PacienteEdicion,
    PacienteFicha,
    PacienteResumen,
)
from app.services import auditoria, consultas
from app.services.comun import ahora, auditar, guardar_archivo, url_archivo

logger = logging.getLogger(__name__)


async def paciente_del_medico(session: AsyncSession, medico: Usuario, paciente_id: int) -> Paciente:
    """Un Médico sólo ve a sus Pacientes: los que dio de alta o los que tienen Estudios suyos."""
    paciente = await session.get(Paciente, paciente_id)
    if paciente is None:
        raise NoEncontrado("Paciente")
    if paciente.medico_alta_id != medico.id:
        tiene_estudio = await session.scalar(
            select(Estudio.id).where(
                Estudio.paciente_id == paciente.id, Estudio.medico_tratante_id == medico.id
            )
        )
        if tiene_estudio is None:
            raise SinPermiso("Ese Paciente no está a tu cargo.")
    return paciente


async def validar_sintomas_contra_patologias(
    session: AsyncSession, sintomas: list[int], patologia_ids: list[int]
) -> list[Patologia]:
    """Validar Diagnóstico (E2): síntoma cardinal o dos secundarios de cada Patología sospechada."""
    patologias = list(await session.scalars(select(Patologia).where(Patologia.id.in_(patologia_ids))))
    if len(patologias) != len(set(patologia_ids)):
        raise ErrorNegocio("PATOLOGIA_INVALIDA", "Alguna Patología no existe.")
    for p in patologias:
        secundarios = [s.concept_id for s in p.secundarios]
        if not validar_diagnostico(sintomas, p.sintoma_cardinal_id, secundarios):
            raise ErrorNegocio(
                "DIAGNOSTICO_NO_VALIDADO",
                f"Los síntomas no incluyen el síntoma cardinal ni dos síntomas secundarios de {p.nombre}.",
            )
    return patologias


async def dar_de_alta_paciente(
    session: AsyncSession, ints: Integraciones, medico: Usuario, datos: PacienteAlta
) -> Paciente:
    if medico.rol != RolUsuario.MEDICO_TRATANTE:
        raise SinPermiso()
    if datos.fecha_nacimiento > ahora().date():
        raise ErrorNegocio("FECHA_NACIMIENTO_INVALIDA", "La fecha de nacimiento no puede ser futura.")
    if datos.nro_afiliado and datos.obra_social_id is None:
        raise ErrorNegocio("OBRA_SOCIAL_REQUERIDA", "Indicá la Obra Social del número de afiliado.")
    if datos.obra_social_id is not None and await session.get(ObraSocial, datos.obra_social_id) is None:
        raise ErrorNegocio("OBRA_SOCIAL_INVALIDA", "La Obra Social no existe.")
    sintomas = sorted(set(datos.sintomas))
    conocidos = set(
        await session.scalars(
            select(SnomedConcepto.concept_id).where(SnomedConcepto.concept_id.in_(sintomas))
        )
    )
    if conocidos != set(sintomas):
        raise ErrorNegocio("SINTOMA_DESCONOCIDO", "Algún síntoma no está en el catálogo SNOMED.")
    await validar_sintomas_contra_patologias(session, sintomas, [d.patologia_id for d in datos.diagnosticos])

    if await session.scalar(select(Paciente.id).where(Paciente.dni == datos.dni)):
        raise Conflicto("PACIENTE_EXISTENTE", "Ya hay un Paciente registrado con ese DNI.")
    if await session.scalar(select(Usuario.id).where(Usuario.email == datos.email)):
        # SUPUESTO S7: la cuenta es 1:1 con el Paciente; un padre o madre con dos hijos usa mails distintos.
        raise Conflicto("EMAIL_EN_USO", "Ya hay una cuenta registrada con ese mail.")

    if datos.familia_codigo:
        await _familia_existente(session, datos.familia_codigo)

    menor = es_menor_de_edad(datos.fecha_nacimiento, ahora().date())
    provisoria = security.password_provisoria()
    usuario = Usuario(
        email=datos.email,
        password_hash=security.hashear_password(provisoria),
        rol=RolUsuario.PACIENTE,
        nombre=datos.nombre,
        apellido=datos.apellido,
        telefono=datos.telefono,
        debe_cambiar_password=True,
    )
    session.add(usuario)
    await session.flush()
    paciente = Paciente(
        usuario_id=usuario.id,
        dni=datos.dni,
        nombre=datos.nombre,
        apellido=datos.apellido,
        fecha_nacimiento=datos.fecha_nacimiento,
        telefono=datos.telefono,
        email_contacto=datos.email,
        es_menor_al_alta=menor,
        obra_social_id=datos.obra_social_id,
        nro_afiliado=datos.nro_afiliado if datos.obra_social_id else None,
        resumen_historia_clinica=datos.resumen_historia_clinica,
        medico_alta_id=medico.id,
    )
    if datos.familia_codigo:  # si no, la base le asigna un número de familia nuevo
        paciente.familia_codigo = datos.familia_codigo
    session.add(paciente)
    await session.flush()
    auditar(session, medico.id, "ALTA_PACIENTE", "paciente", paciente.id, None)
    if datos.familia_codigo:
        auditar(
            session,
            medico.id,
            "VINCULAR_FAMILIA",
            "paciente",
            paciente.id,
            None,
            {"texto": f"Familia {datos.familia_codigo} desde el alta"},
        )
    session.add_all(PacienteSintoma(paciente_id=paciente.id, concept_id=c) for c in sintomas)
    session.add_all(
        DiagnosticoPresuntivo(
            paciente_id=paciente.id,
            patologia_id=d.patologia_id,
            tipo_sospecha=d.tipo_sospecha,
            medico_id=medico.id,
        )
        for d in {d.patologia_id: d for d in datos.diagnosticos}.values()
    )
    if datos.familiares:  # el Familiograma es opcional (C1): si la API falla, el alta sigue igual
        await cargar_familiograma(session, ints, medico, paciente, datos.familiares, bloqueante=False)

    destinatario = datos.email
    saludo = "Hola. Te damos de alta en LisoGen en nombre de tu hijo o hija." if menor else "Hola."

    async def _enviar_credenciales() -> None:
        await ints.mail.enviar(
            destinatario=destinatario,
            asunto="LisoGen: tus credenciales de acceso",
            cuerpo=(
                f"{saludo}\nTu Médico Tratante te registró en LisoGen para seguir tu Estudio genético.\n\n"
                f"Usuario: {destinatario}\nContraseña provisoria: {provisoria}\n\n"
                "La primera vez que ingreses te vamos a pedir que la cambies."
            ),
        )

    al_confirmar(session, _enviar_credenciales)
    return paciente


async def cargar_familiograma(
    session: AsyncSession,
    ints: Integraciones,
    medico: Usuario,
    paciente: Paciente,
    familiares: list[FamiliarEntrada],
    *,
    bloqueante: bool = True,
) -> None:
    """E3: registra a los familiares (puede no haber nuevos: entonces regenera la imagen), envía el árbol
    completo a la API de familiograma y asocia el SVG y sus advertencias al Paciente.

    `bloqueante=False` (alta del Paciente): si la API no genera la imagen, los familiares se guardan igual
    y queda la advertencia FAMILIOGRAMA_PENDIENTE para regenerarlo desde la ficha."""
    ids = {f.patologia_diagnosticada_id for f in familiares if f.patologia_diagnosticada_id}
    if ids:
        existentes = set(await session.scalars(select(Patologia.id).where(Patologia.id.in_(ids))))
        if existentes != ids:
            raise ErrorNegocio("PATOLOGIA_INVALIDA", "Alguna Patología de los familiares no existe.")
    session.add_all(
        Familiar(
            paciente_id=paciente.id,
            parentesco=f.parentesco,
            nombre=f.nombre,
            apellido=f.apellido,
            lado=f.lado,
            sintomas=f.sintomas,
            patologia_diagnosticada=f.patologia_diagnosticada_id,
        )
        for f in familiares
    )
    await session.flush()
    todos = (
        await session.execute(
            select(Familiar, Patologia.nombre)
            .outerjoin(Patologia, Patologia.id == Familiar.patologia_diagnosticada)
            .where(Familiar.paciente_id == paciente.id)
            .order_by(Familiar.id)
        )
    ).all()
    arbol = mapeo.armar_personas(
        mapeo.PacienteInterno(paciente.nombre, paciente.apellido, paciente.fecha_nacimiento),
        [mapeo.FamiliarInterno(f.parentesco, f.nombre, f.apellido, f.lado, n) for f, n in todos],
        hoy=ahora().date(),
    )
    try:
        imagen = await _generar_excluyendo_sin_referencia(ints, arbol)
    except ErrorNegocio as e:
        if bloqueante:
            raise
        logger.warning("Familiograma del paciente %s pendiente: %s", paciente.id, e.code)
        pendiente = Advertencia(
            "FAMILIOGRAMA_PENDIENTE",
            f"No se pudo generar el Familiograma. {e.message} Los familiares quedaron guardados: "
            "generalo de nuevo desde la ficha.",
        )
        paciente.familiograma_advertencias = [asdict(a) for a in (*arbol.advertencias, pendiente)]
        _auditar_familiograma(session, medico, paciente, len(familiares), "la imagen quedó pendiente")
        return
    advertencias = [*arbol.advertencias, *imagen.advertencias]
    if advertencias:  # sólo los códigos: los mensajes describen a los familiares
        logger.warning(
            "Familiograma del paciente %s con advertencias: %s", paciente.id, [a.codigo for a in advertencias]
        )
    archivo = await guardar_archivo(
        session,
        ints,
        tipo=TipoArchivo.FAMILIOGRAMA_PDF,  # el tipo conserva su nombre histórico; el contenido es SVG
        nombre=f"familiograma-{paciente.id}.svg",
        mime=imagen.mime,
        contenido=imagen.contenido,
        subido_por=medico.id,
    )
    paciente.familiograma_archivo_id = archivo.id
    paciente.familiograma_advertencias = [asdict(a) for a in advertencias]
    _auditar_familiograma(session, medico, paciente, len(familiares), "imagen generada")


def _auditar_familiograma(
    session: AsyncSession, medico: Usuario, paciente: Paciente, nuevos: int, resultado: str
) -> None:
    familiares = f"{nuevos} familiar{'es' if nuevos != 1 else ''} nuevo{'s' if nuevos != 1 else ''}"
    auditar(
        session,
        medico.id,
        "CARGAR_FAMILIOGRAMA",
        "paciente",
        paciente.id,
        None,
        {"texto": f"{familiares}, {resultado}"},
    )


# Errores de la API que señalan a un familiar al que le falta su persona de referencia (por ejemplo, un tío
# paterno sin abuelo paterno). Ese familiar se deja fuera del dibujo; el resto del árbol se dibuja igual.
SIN_REFERENCIA: Final = frozenset(
    {"FALTA_PERSONA_DE_REFERENCIA", "LADO_MATERNO_NO_DEDUCIBLE", "LADO_PATERNO_NO_DEDUCIBLE"}
)
MAX_INTENTOS_FAMILIOGRAMA: Final = 3  # cubre exclusiones en cadena (sin tío no hay primo)


async def _generar_excluyendo_sin_referencia(
    ints: Integraciones, arbol: mapeo.ResultadoMapeo
) -> Familiograma:
    """Genera la imagen; si la API marca familiares sin persona de referencia, los excluye (con su
    advertencia) y reintenta. No inventa personas para completar el árbol. Agrega a
    `arbol.advertencias` lo excluido. ErrorNegocio si no se puede generar."""
    vivos = list(range(len(arbol.personas)))  # posición en el pedido → posición en `arbol`
    for intento in range(1, MAX_INTENTOS_FAMILIOGRAMA + 1):
        personas = [arbol.personas[i] for i in vivos]
        etiquetas = [arbol.etiquetas[i] for i in vivos]
        try:
            return await ints.familiograma.generar(personas=personas)
        except mapeo.ErrorMapeo as e:
            raise ErrorNegocio("FAMILIOGRAMA_DATOS_INVALIDOS", str(e)) from e
        except ErrorFamiliograma as e:
            excluir: dict[int, str] = {}
            if e.status == 422 and e.detalles:
                for d in e.detalles:
                    codigo, _, motivo = d.mensaje.partition(":")
                    partes = d.ruta.split(".")
                    if codigo.strip() not in SIN_REFERENCIA or len(partes) < 2 or not partes[1].isdigit():
                        excluir = {}
                        break
                    pos = int(partes[1])
                    if pos == 0 or pos >= len(vivos):  # el Paciente nunca se excluye
                        excluir = {}
                        break
                    excluir[pos] = motivo.strip()
            if not excluir or intento == MAX_INTENTOS_FAMILIOGRAMA:
                raise _rechazo_familiograma(e, etiquetas) from e
            for pos, motivo in sorted(excluir.items()):
                arbol.advertencias.append(
                    Advertencia(
                        "FAMILIAR_SIN_REFERENCIA",
                        f"No se dibujó al {etiquetas[pos][0].lower()}{etiquetas[pos][1:]}: {motivo} Cargá a "
                        "esa persona y generá el Familiograma de nuevo.",
                    )
                )
            vivos = [v for pos, v in enumerate(vivos) if pos not in excluir]
    raise AssertionError("inalcanzable")


def _rechazo_familiograma(e: ErrorFamiliograma, etiquetas: list[str]) -> ErrorNegocio:
    """Traduce el error de la API para el Médico. 401/400/415 son de configuración o bugs nuestros: se
    registran (sin la clave ni los datos enviados) y al usuario le llega un mensaje genérico."""
    if e.status == 422:
        problemas, campos = [], []
        for d in e.detalles:
            partes = d.ruta.split(".")
            quien = "El árbol familiar"
            if len(partes) >= 2 and partes[0] == "personas" and partes[1].isdigit():
                i = int(partes[1])
                quien = etiquetas[i] if i < len(etiquetas) else f"Persona {i}"
                if len(partes) > 2:
                    campos.append(f"{quien} · {'.'.join(partes[2:])}")
            motivo = d.mensaje.split(":", 1)[-1].strip() or d.mensaje
            problemas.append(f"{quien}: {motivo}")
        detalle = "; ".join(problemas) or "revisá los parentescos cargados."
        return ErrorNegocio(
            "FAMILIOGRAMA_DATOS_INVALIDOS",
            f"El servicio de familiograma rechazó el árbol familiar. {detalle}",
            campos=campos,
        )
    if e.status == 413:
        return ErrorNegocio(
            "FAMILIOGRAMA_DEMASIADO_GRANDE",
            "El árbol familiar supera el tamaño que admite el servicio (1 MiB).",
        )
    if e.status == 401:
        logger.error("API de familiograma: HTTP 401, revisar FAMILIOGRAMA_API_KEY")
        return ErrorNegocio(
            "FAMILIOGRAMA_NO_DISPONIBLE",
            "El servicio de familiograma no está disponible por ahora. Avisá a soporte.",
            status=502,
        )
    if e.status in (400, 415):
        logger.error("API de familiograma: HTTP %s (%s), pedido mal armado por LisoGen", e.status, e.codigo)
        return ErrorNegocio(
            "FAMILIOGRAMA_ERROR_INTERNO",
            "No pudimos generar el Familiograma por un error de LisoGen. Avisá a soporte.",
            status=502,
        )
    logger.warning("API de familiograma sin respuesta válida: HTTP %s", e.status)
    return ErrorNegocio(
        "FAMILIOGRAMA_SIN_RESPUESTA",
        "El servicio de familiograma no respondió. Probá de nuevo en unos minutos.",
        status=502,
    )


# --- Historial de la familia -----------------------------------------------------------------


async def _familia_existente(session: AsyncSession, codigo: str) -> None:
    if not await session.scalar(select(Paciente.id).where(Paciente.familia_codigo == codigo).limit(1)):
        raise ErrorNegocio(
            "FAMILIA_INEXISTENTE", f"No hay ningún Paciente con el número de familia {codigo}."
        )


async def vincular_familia(
    session: AsyncSession, medico: Usuario, paciente: Paciente, codigo: str, ip: str | None
) -> None:
    """Une al Paciente (a cargo del Médico) a la familia de otro Paciente. El número lo aporta el Paciente o
    su familia, como prueba del vínculo (SUPUESTO S41); el cambio queda en la auditoría."""
    if codigo == paciente.familia_codigo:
        return
    await _familia_existente(session, codigo)
    anterior = paciente.familia_codigo
    paciente.familia_codigo = codigo
    auditar(
        session,
        medico.id,
        "VINCULAR_FAMILIA",
        "paciente",
        paciente.id,
        ip,
        {"cambios": [{"campo": "familia_codigo", "antes": anterior, "despues": codigo}]},
    )


_CAMPOS_TEXTO: Final = ("nombre", "apellido", "telefono", "email_contacto", "resumen_historia_clinica")
_OBLIGATORIOS: Final = frozenset(_CAMPOS_TEXTO)


async def editar_paciente(
    session: AsyncSession, medico: Usuario, paciente: Paciente, datos: PacienteEdicion, ip: str | None
) -> None:
    """Corrige datos del Paciente (sólo los campos enviados). Cada cambio queda en la auditoría con el valor
    anterior y el nuevo. Nombre, apellido y teléfono se copian a su cuenta; el mail de ingreso no cambia."""
    enviados = datos.model_fields_set
    if any(getattr(datos, c) is None for c in enviados & _OBLIGATORIOS):
        raise ErrorNegocio(
            "DATO_OBLIGATORIO", "Nombre, apellido, teléfono, mail y resumen no pueden quedar vacíos."
        )
    nuevo_os = datos.obra_social_id if "obra_social_id" in enviados else paciente.obra_social_id
    if nuevo_os is not None and await session.get(ObraSocial, nuevo_os) is None:
        raise ErrorNegocio("OBRA_SOCIAL_INVALIDA", "La Obra Social no existe.")
    nuevo_afiliado = datos.nro_afiliado if "nro_afiliado" in enviados else paciente.nro_afiliado
    if nuevo_os is None:
        nuevo_afiliado = None  # particular: sin número de afiliado
    elif nuevo_afiliado == "":
        nuevo_afiliado = None

    async def _os(os_id: int | None) -> str | None:
        return (
            await session.scalar(select(ObraSocial.nombre).where(ObraSocial.id == os_id)) if os_id else None
        )

    cambios: list[dict[str, str | None]] = []
    for campo in _CAMPOS_TEXTO:
        if campo in enviados and getattr(datos, campo) != getattr(paciente, campo):
            cambios.append(
                {"campo": campo, "antes": getattr(paciente, campo), "despues": getattr(datos, campo)}
            )
            setattr(paciente, campo, getattr(datos, campo))
    if nuevo_os != paciente.obra_social_id:
        cambios.append(
            {
                "campo": "obra_social",
                "antes": await _os(paciente.obra_social_id),
                "despues": await _os(nuevo_os),
            }
        )
        paciente.obra_social_id = nuevo_os
    if nuevo_afiliado != paciente.nro_afiliado:
        cambios.append({"campo": "nro_afiliado", "antes": paciente.nro_afiliado, "despues": nuevo_afiliado})
        paciente.nro_afiliado = nuevo_afiliado
    if not cambios:
        return
    if paciente.usuario_id is not None and {"nombre", "apellido", "telefono"} & {c["campo"] for c in cambios}:
        cuenta = await session.get(Usuario, paciente.usuario_id)
        if cuenta is not None:
            cuenta.nombre, cuenta.apellido, cuenta.telefono = (
                paciente.nombre,
                paciente.apellido,
                paciente.telefono,
            )
    auditar(session, medico.id, "EDITAR_PACIENTE", "paciente", paciente.id, ip, {"cambios": cambios})


def _a_cargo(medico: Usuario) -> ColumnElement[bool]:
    """Pacientes del Médico: los que dio de alta o los que tienen Estudios suyos."""
    estudios_mios = select(Estudio.paciente_id).where(Estudio.medico_tratante_id == medico.id)
    return or_(Paciente.medico_alta_id == medico.id, Paciente.id.in_(estudios_mios))


async def historial_familia(
    session: AsyncSession, medico: Usuario, codigo: str, ip: str | None
) -> HistorialFamilia:
    """Pacientes de la familia con sus Estudios y resultados, y los familiares que declararon. Sólo para el
    Médico tratante de algún miembro (SUPUESTO S41); sin DNI ni datos de contacto, y con auditoría."""
    miembros = list(
        await session.scalars(
            select(Paciente).where(Paciente.familia_codigo == codigo).order_by(Paciente.fecha_nacimiento)
        )
    )
    if not miembros:
        raise NoEncontrado("familia", "la")
    propios = set(
        await session.scalars(select(Paciente.id).where(Paciente.familia_codigo == codigo, _a_cargo(medico)))
    )
    if not propios:
        raise SinPermiso("Ningún Paciente de esa familia está a tu cargo.")
    auditar(session, medico.id, "VER_HISTORIAL_FAMILIA", "familia", int(codigo.removeprefix("FAM-")), ip)

    ids = [m.id for m in miembros]
    estudios = (
        await session.execute(
            select(Estudio, Resultado.tipo)
            .outerjoin(Resultado, Resultado.estudio_id == Estudio.id)
            .where(Estudio.paciente_id.in_(ids))
            .order_by(Estudio.created_at.desc(), Estudio.id.desc())
        )
    ).all()
    patologias: dict[int, list[str]] = {}
    if estudios:
        for eid, nombre in await session.execute(
            select(EstudioPatologia.estudio_id, Patologia.nombre)
            .join(Patologia, Patologia.id == EstudioPatologia.patologia_id)
            .where(EstudioPatologia.estudio_id.in_([e.id for e, _ in estudios]))
            .order_by(Patologia.nombre)
        ):
            patologias.setdefault(eid, []).append(nombre)
    por_paciente: dict[int, list[EstudioFamilia]] = {}
    for e, resultado in estudios:
        por_paciente.setdefault(e.paciente_id, []).append(
            EstudioFamilia(
                codigo=e.codigo,
                tipo=e.tipo,
                estado=e.estado,
                estado_etiqueta=etiqueta(e.estado),
                patologias=patologias.get(e.id, []),
                resultado=resultado,
                created_at=e.created_at,
            )
        )
    declarados: dict[int, list[FamiliarSalida]] = {}
    for f, n in await session.execute(
        select(Familiar, Patologia.nombre)
        .outerjoin(Patologia, Patologia.id == Familiar.patologia_diagnosticada)
        .where(Familiar.paciente_id.in_(ids))
        .order_by(Familiar.id)
    ):
        declarados.setdefault(f.paciente_id, []).append(
            FamiliarSalida(
                parentesco=f.parentesco,
                nombre=f.nombre,
                apellido=f.apellido,
                lado=f.lado,
                sintomas=f.sintomas,
                patologia_diagnosticada=n,
            )
        )
    return HistorialFamilia(
        familia_codigo=codigo,
        miembros=[
            MiembroFamilia(
                paciente_id=m.id if m.id in propios else None,
                nombre_completo=m.nombre_completo,
                fecha_nacimiento=m.fecha_nacimiento,
                estudios=por_paciente.get(m.id, []),
                familiares_declarados=declarados.get(m.id, []),
            )
            for m in miembros
        ],
    )


async def buscar_pacientes(session: AsyncSession, medico: Usuario, texto: str) -> list[PacienteResumen]:
    estudios_mios = select(Estudio.paciente_id).where(Estudio.medico_tratante_id == medico.id)
    consulta = (
        select(Paciente, ObraSocial.nombre, func.count(Estudio.id))
        .outerjoin(ObraSocial, ObraSocial.id == Paciente.obra_social_id)
        .outerjoin(Estudio, Estudio.paciente_id == Paciente.id)
        .where(or_(Paciente.medico_alta_id == medico.id, Paciente.id.in_(estudios_mios)))
        .group_by(Paciente.id, ObraSocial.nombre)
        .order_by(Paciente.apellido, Paciente.nombre)
        .limit(100)
    )
    texto = texto.strip()
    if texto:
        patron = f"%{texto}%"
        consulta = consulta.where(
            or_(Paciente.dni.ilike(patron), Paciente.apellido.ilike(patron), Paciente.nombre.ilike(patron))
        )
    filas = (await session.execute(consulta)).all()
    return [
        PacienteResumen(
            id=p.id,
            dni=p.dni,
            nombre_completo=p.nombre_completo,
            fecha_nacimiento=p.fecha_nacimiento,
            obra_social=os_nombre,
            cantidad_estudios=n,
        )
        for p, os_nombre, n in filas
    ]


async def ficha(
    session: AsyncSession,
    ints: Integraciones,
    usuario: Usuario,
    paciente: Paciente,
    ip: str | None,
    *,
    registrar_consulta: bool = True,
) -> PacienteFicha:
    if registrar_consulta:
        auditar(session, usuario.id, "VER_FICHA", "paciente", paciente.id, ip)
    sintomas = await session.execute(
        select(SnomedConcepto)
        .join(PacienteSintoma, PacienteSintoma.concept_id == SnomedConcepto.concept_id)
        .where(PacienteSintoma.paciente_id == paciente.id)
        .order_by(SnomedConcepto.termino)
    )
    diagnosticos = await session.execute(
        select(DiagnosticoPresuntivo, Patologia.nombre)
        .join(Patologia, Patologia.id == DiagnosticoPresuntivo.patologia_id)
        .where(DiagnosticoPresuntivo.paciente_id == paciente.id)
    )
    familiares = await session.execute(
        select(Familiar, Patologia.nombre)
        .outerjoin(Patologia, Patologia.id == Familiar.patologia_diagnosticada)
        .where(Familiar.paciente_id == paciente.id)
        .order_by(Familiar.id)
    )
    os_nombre = (
        await session.scalar(select(ObraSocial.nombre).where(ObraSocial.id == paciente.obra_social_id))
        if paciente.obra_social_id
        else None
    )
    return PacienteFicha(
        id=paciente.id,
        familia_codigo=paciente.familia_codigo,
        dni=paciente.dni,
        nombre=paciente.nombre,
        apellido=paciente.apellido,
        fecha_nacimiento=paciente.fecha_nacimiento,
        telefono=paciente.telefono,
        email_contacto=paciente.email_contacto,
        es_menor_al_alta=paciente.es_menor_al_alta,
        obra_social=os_nombre,
        nro_afiliado=paciente.nro_afiliado,
        resumen_historia_clinica=paciente.resumen_historia_clinica,
        sintomas=[Concepto(concept_id=c.concept_id, termino=c.termino) for c in sintomas.scalars()],
        diagnosticos=[
            DiagnosticoSalida(patologia_id=d.patologia_id, patologia=n, tipo_sospecha=d.tipo_sospecha)
            for d, n in diagnosticos
        ],
        familiares=[
            FamiliarSalida(
                parentesco=f.parentesco,
                nombre=f.nombre,
                apellido=f.apellido,
                lado=f.lado,
                sintomas=f.sintomas,
                patologia_diagnosticada=n,
            )
            for f, n in familiares
        ],
        familiograma_url=await url_archivo(session, ints, paciente.familiograma_archivo_id),
        familiograma_mime=await session.scalar(
            select(Archivo.mime).where(Archivo.id == paciente.familiograma_archivo_id)
        )
        if paciente.familiograma_archivo_id
        else None,
        familiograma_advertencias=[AdvertenciaSalida(**a) for a in paciente.familiograma_advertencias or []],
        estudios=await consultas.resumenes(
            session, Estudio.paciente_id == paciente.id, orden=[Estudio.created_at.desc(), Estudio.id.desc()]
        ),
        alta_at=paciente.created_at,
        alta_por=auditoria.actor(await session.get(Usuario, paciente.medico_alta_id)),
        obra_social_id=paciente.obra_social_id,
        cambios=await auditoria.cambios_del_paciente(session, paciente.id),
    )
