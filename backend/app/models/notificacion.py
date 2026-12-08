from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Integer, SmallInteger, func
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.enums import CanalNotif, EstadoMail, ServicioExterno
from app.models.base import Base, pg_enum


class Notificacion(Base):
    """Aviso interno (APP) o correo con estado de despacho (MAIL)."""

    __tablename__ = "notificacion"
    id: Mapped[int] = mapped_column(primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuario.id", ondelete="CASCADE"))
    estudio_id: Mapped[int | None] = mapped_column(ForeignKey("estudio.id"))
    turno_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("turno.id"), index=True)
    canal: Mapped[CanalNotif] = mapped_column(pg_enum(CanalNotif, "canal_notif"))
    asunto: Mapped[str]
    cuerpo: Mapped[str]
    leida_at: Mapped[datetime | None]
    enviada_at: Mapped[datetime | None]
    mail_estado: Mapped[EstadoMail | None] = mapped_column(pg_enum(EstadoMail, "estado_mail"))
    mail_destinatario: Mapped[str | None]
    mail_aviso_id: Mapped[str | None]
    mail_consultar_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ChatbotMensaje(Base):
    __tablename__ = "chatbot_mensaje"
    id: Mapped[int] = mapped_column(primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuario.id", ondelete="CASCADE"))
    pregunta: Mapped[str]
    respuesta: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class IntegracionLog(Base):
    __tablename__ = "integracion_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    servicio: Mapped[ServicioExterno] = mapped_column(pg_enum(ServicioExterno, "servicio_externo"))
    operacion: Mapped[str]
    estudio_id: Mapped[int | None] = mapped_column(ForeignKey("estudio.id"))
    request: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    http_status: Mapped[int | None] = mapped_column(SmallInteger)
    ok: Mapped[bool]
    duracion_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class AuditoriaAcceso(Base):
    __tablename__ = "auditoria_acceso"
    id: Mapped[int] = mapped_column(primary_key=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuario.id"))
    accion: Mapped[str]
    entidad: Mapped[str]
    entidad_id: Mapped[int]
    ip: Mapped[str | None] = mapped_column(INET)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
