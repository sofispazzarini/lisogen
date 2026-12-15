"""DimFecha: fila 0 (Sin fecha) y un día por fila del 2025-01-01 al 2027-12-31."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

FILA_SIN_FECHA = text(
    "INSERT INTO dim_fecha VALUES (0, NULL, NULL, NULL, NULL, 'Sin fecha', NULL, NULL, NULL)"
)

# es_habil no descuenta feriados: sólo lunes a viernes.
CALENDARIO = text(
    """
    INSERT INTO dim_fecha
      (fecha_key, fecha, anio, trimestre, mes_numero, mes_nombre, dia, dia_semana, es_habil)
    SELECT
      to_char(d, 'YYYYMMDD')::int,
      d::date,
      extract(year FROM d)::smallint,
      extract(quarter FROM d)::smallint,
      extract(month FROM d)::smallint,
      (ARRAY['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto',
             'Septiembre','Octubre','Noviembre','Diciembre'])[extract(month FROM d)::int],
      extract(day FROM d)::smallint,
      (ARRAY['Domingo','Lunes','Martes','Miércoles','Jueves','Viernes','Sábado'])
        [extract(dow FROM d)::int + 1],
      extract(isodow FROM d) < 6
    FROM generate_series(DATE '2025-01-01', DATE '2027-12-31', INTERVAL '1 day') AS g(d)
    """
)


async def cargar(conn: AsyncConnection) -> None:
    # Una sentencia por llamada: asyncpg no admite varias en un mismo execute.
    await conn.execute(FILA_SIN_FECHA)
    await conn.execute(CALENDARIO)
