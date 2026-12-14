# BI de LisoGen: Data Warehouse y tablero del Gerente Médico

## Arquitectura

1. **Fuente**: la base operativa `lisogen` (para la demo, su copia `lisogen_bi` con ~600 Estudios del seed de BI).
2. **ETL** (`python -m app.etl`, `backend/app/etl/`): recrea `lisogen_dw` en una sola transacción y corre 11 validaciones; si una falla, hace rollback y el DW queda como estaba. Cada corrida queda en `etl_corrida`.
3. **DW** (`lisogen_dw`): modelo estrella con 3 hechos (`fact_estudio`, `fact_paso_estado`, `fact_movimiento_financiero`) y 10 dimensiones.
4. **API** (`/api/bi/*`, `backend/app/bi/`): la lee el rol `bi_reader` (solo `SELECT`). Agrega con SQL, solo para el rol GERENTE_MEDICO.
5. **Tablero** (`/bi`, `frontend/src/modules/bi/`): Vue + shadcn-vue + Unovis. Muestra y formatea; no calcula métricas.

## Levantar el tablero (coloquio)

Requisito: el Postgres del compose `lisogen` corriendo. El script no lo levanta, porque eso publicaría el 5433.

```bash
./scripts/bi-demo.sh up         # API en 127.0.0.1:8001 + front en :5174; imprime la URL y el usuario
./scripts/bi-demo.sh down       # frena la API y el front
./scripts/bi-demo.sh recargar   # recrea lisogen_bi, corre lector y ETL (con la API frenada)
```

- Tablero: http://localhost:5174/bi, con `gerente@lisogen-demo.com.ar` y la contraseña del seed demo.
- Corte del ETL: `2026-12-14` por defecto. Se cambia con `BI_CORTE=AAAA-MM-DD ./scripts/bi-demo.sh recargar`.
- El script no lee ni imprime contraseñas. Las URLs las arma compose con `POSTGRES_DB=lisogen_bi`.
- Cada paso que escribe verifica antes que la base sea `lisogen_bi`.

## Recrear todo desde cero

```bash
./scripts/bi-demo.sh down
./scripts/bi-demo.sh recargar
./scripts/bi-demo.sh up
```

`recargar` hace, contra `lisogen_bi`:

1. `DROP DATABASE` y `CREATE DATABASE`.
2. `alembic upgrade head`.
3. `python -m app.seed grabacion`.
4. `python -m app.seed bi`.
5. `python -m app.etl.lector`: crea o rota el rol `bi_reader`.
6. `python -m app.etl --corte 2026-12-14`, que lee `lisogen_bi` y escribe `lisogen_dw`.

## Tests

### Backend

Desde `backend/`:

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy app
```

Tests del tablero contra el DW real, en un contenedor efímero:

```bash
docker compose run --rm --no-deps -T -u root \
  -e TEST_DATABASE_URL=postgresql+asyncpg://<usuario>:<clave>@postgres:5432/lisogen_bi \
  api sh -c 'uv sync --quiet --group dev && uv run pytest -q tests/integration/test_bi.py'
```

Se saltean solos si el DW no está disponible.

### Front

Desde `frontend/`:

```bash
npm run lint && npm run typecheck && npm test && npm run build
```

## Capturas (`docs/bi/capturas/`, 1440×900)

| Archivo | Qué muestra |
|---|---|
| `01-pulso.png` | ¿Cómo estamos hoy? |
| `02-cuellos.png` | ¿Dónde se traba el proceso? |
| `02b-cuellos-drill.png` | Drill de la etapa "Pago y turno" a sus estados |
| `03-plata.png` | ¿Cuánto entra y cuánto falta cobrar? |
| `03b-plata-mes.png` | Caja: 2026 › T4 por mes |
| `04-logistica.png` | ¿Dónde se pierden muestras y turnos? |
| `05-diagnostico.png` | ¿Qué encuentra el laboratorio? |
| `06-modelo.png` | Cómo está hecho: camino del dato, última carga, validaciones y tablas |
| `oscuro/*.png` | Las mismas pantallas con `prefers-color-scheme: dark` |
