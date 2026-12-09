from datetime import datetime

from sqlalchemy import ForeignKey, Integer, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.enums import EstadoReevaluacionVus
from app.models.base import Base, pg_enum


class ReevaluacionVus(Base):
    __tablename__ = "reevaluacion_vus"

    id: Mapped[int] = mapped_column(primary_key=True)
    estudio_origen_id: Mapped[int] = mapped_column(ForeignKey("estudio.id", ondelete="CASCADE"))
    exoma_id: Mapped[int] = mapped_column(ForeignKey("estudio.id", ondelete="CASCADE"))
    patologia_id: Mapped[int] = mapped_column(Integer, ForeignKey("patologia.id"))
    genes_evaluados: Mapped[list[str]] = mapped_column(JSONB, default=list)
    programada_para: Mapped[datetime]
    estado: Mapped[EstadoReevaluacionVus] = mapped_column(
        pg_enum(EstadoReevaluacionVus, "estado_reevaluacion_vus"),
        default=EstadoReevaluacionVus.PENDIENTE,
    )
    estudio_reevaluacion_id: Mapped[int | None] = mapped_column(ForeignKey("estudio.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    procesada_at: Mapped[datetime | None]
