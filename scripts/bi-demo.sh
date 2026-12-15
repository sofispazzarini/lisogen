#!/usr/bin/env bash
# Tablero de BI para el coloquio.
#
#   ./scripts/bi-demo.sh up         API en 127.0.0.1:8001 (contra lisogen_bi) + front en :5174
#   ./scripts/bi-demo.sh down       frena los dos
#   ./scripts/bi-demo.sh recargar   recrea lisogen_bi (migraciones + seeds) y corre lector + ETL
#
# Necesita el Postgres del compose `lisogen` ya corriendo: el script nunca lo levanta (publicaría el 5433,
# que usa otro proyecto). Las URLs de conexión las arma compose con POSTGRES_DB=lisogen_bi: el script no lee
# ni imprime contraseñas.
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ"

BASE_BI=lisogen_bi
API_CONTENEDOR=lisogen-bi-api
API_PUERTO=8001
FRONT_PUERTO=5174
CORTE="${BI_CORTE:-2026-12-14}"
ESTADO="${XDG_RUNTIME_DIR:-/tmp}/lisogen-bi-demo"
VITE_PID="$ESTADO/vite.pid"
VITE_LOG="$ESTADO/vite.log"

# Mismo proyecto compose `lisogen` (red y Postgres compartidos) pero con imágenes propias (lisogen-bi-api):
# así el worktree no pisa la imagen lisogen-api del proyecto principal.
DC=(docker compose -f docker-compose.yml -f docker-compose.bi.yml)

# compose arma DATABASE_URL con ${POSTGRES_DB}: así todo apunta a lisogen_bi sin tocar credenciales.
export POSTGRES_DB="$BASE_BI"

MOCKS=(
  -e INTEGRACIONES_MODO=mock -e APIGEN_MODO=mock -e CUPONES_MODO=mock -e OBRAS_SOCIALES_MODO=mock
  -e SNOMED_MODO=cache -e CDSS_MODO=mock -e FAMILIOGRAMA_MODO=mock -e CHATBOT_MODO=mock -e FEDEX_MODO=mock
  -e RUTAS_MODO=mock -e MAIL_MODO=memoria -e STORAGE_MODO=memoria -e SCHEDULER_ACTIVO=false
  -e MERCADOPAGO_HABILITADO=false
)
# Corta si DATABASE_URL no termina en /lisogen_bi: ningún paso puede escribir en otra base.
GUARDA='case "$DATABASE_URL" in */lisogen_bi) ;; *) echo "DATABASE_URL no apunta a lisogen_bi: corto" >&2; exit 9;; esac;'

falla() { echo "ERROR: $*" >&2; exit 1; }
paso() { echo "==> $*"; }

requiere() {
  command -v "$1" >/dev/null 2>&1 || falla "falta '$1' en el PATH"
}

psql_pg() {  # psql adentro del contenedor, con el usuario de su propio entorno (sin contraseña)
  "${DC[@]}" exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -v ON_ERROR_STOP=1 -Atq "$@"' psql "$@"
}

verificar_postgres() {
  requiere docker
  local corriendo
  corriendo="$("${DC[@]}" ps --status running -q postgres 2>/dev/null || true)"
  [ -n "$corriendo" ] \
    || falla "el Postgres del compose 'lisogen' no está corriendo. Levantalo vos (este script no lo hace: publicaría el 5433)."
}

puerto_ocupado() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

contenedor_api() { docker ps -aq --filter "name=^${API_CONTENEDOR}$"; }

esperar() {  # esperar <url> <nombre>
  for _ in $(seq 1 60); do
    curl -sf -o /dev/null "$1" && return 0
    sleep 1
  done
  falla "$2 no respondió en 60 s ($1)"
}

cmd_up() {
  requiere curl
  requiere node
  verificar_postgres

  paso "Verificando el DW"
  [ "$(psql_pg -d postgres -c "SELECT count(*) FROM pg_database WHERE datname = 'lisogen_dw'")" = 1 ] \
    || falla "no existe la base lisogen_dw. Corré: ./scripts/bi-demo.sh recargar"
  local corridas
  corridas="$(psql_pg -d lisogen_dw -c "SELECT count(*) FROM etl_corrida" 2>/dev/null || echo 0)"
  [ "${corridas:-0}" -gt 0 ] || falla "lisogen_dw no tiene datos (sin corridas del ETL). Corré: ./scripts/bi-demo.sh recargar"
  local estudios
  estudios="$(psql_pg -d lisogen_dw -c "SELECT count(*) FROM fact_estudio")"
  echo "    lisogen_dw: $estudios estudios, $corridas corrida(s) del ETL"

  [ -z "$(contenedor_api)" ] || falla "ya existe el contenedor $API_CONTENEDOR. Corré primero: ./scripts/bi-demo.sh down"
  puerto_ocupado "$API_PUERTO" && falla "el puerto $API_PUERTO está ocupado"
  puerto_ocupado "$FRONT_PUERTO" && falla "el puerto $FRONT_PUERTO está ocupado"

  paso "Construyendo la imagen de la API"
  "${DC[@]}" build -q api

  paso "Levantando la API en 127.0.0.1:$API_PUERTO (base $BASE_BI)"
  "${DC[@]}" run -d --rm --no-deps --name "$API_CONTENEDOR" -p "127.0.0.1:$API_PUERTO:8000" \
    -e VERIFICAR_DISPOSITIVO=false -e "WEB_ORIGIN=http://localhost:$FRONT_PUERTO" "${MOCKS[@]}" \
    api sh -c "$GUARDA exec uvicorn app.main:app --host 0.0.0.0 --port 8000" >/dev/null

  paso "Levantando el front en :$FRONT_PUERTO"
  mkdir -p "$ESTADO"
  if [ ! -d frontend/node_modules ]; then
    requiere npm
    (cd frontend && npm ci --no-audit --no-fund)
  fi
  # Sesión y grupo de procesos propios (setsid): el PID que guarda el `sh` es el del líder del grupo, y
  # `down` frena el grupo entero sin tocar otros vite.
  (cd frontend && VITE_API_URL="http://localhost:$API_PUERTO" VITE_PID="$VITE_PID" FRONT_PUERTO="$FRONT_PUERTO" \
    setsid sh -c 'echo $$ >"$VITE_PID"; exec node node_modules/vite/bin/vite.js --port "$FRONT_PUERTO" --strictPort' \
    </dev/null >"$VITE_LOG" 2>&1 &)

  for _ in $(seq 1 10); do
    [ -s "$VITE_PID" ] && break
    sleep 0.2
  done
  paso "Esperando que respondan"
  esperar "http://127.0.0.1:$API_PUERTO/salud" "la API"
  esperar "http://localhost:$FRONT_PUERTO/" "el front"

  cat <<EOF

Tablero listo:  http://localhost:$FRONT_PUERTO/bi
Usuario:        gerente@lisogen-demo.com.ar
Contraseña:     Demo-2026!   (usuario demo del seed)
API:            http://127.0.0.1:$API_PUERTO  (contenedor $API_CONTENEDOR)
Log del front:  $VITE_LOG
Para frenar:    ./scripts/bi-demo.sh down
EOF
}

cmd_down() {
  requiere docker
  if [ -n "$(contenedor_api)" ]; then
    paso "Frenando la API ($API_CONTENEDOR)"
    docker stop "$API_CONTENEDOR" >/dev/null
  else
    echo "    la API no estaba levantada"
  fi
  if [ -f "$VITE_PID" ]; then
    local pid
    pid="$(cat "$VITE_PID")"
    if kill -0 "$pid" 2>/dev/null; then
      paso "Frenando el front (grupo $pid)"
      kill -- "-$pid" 2>/dev/null || kill "$pid"
      for _ in $(seq 1 10); do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.5
      done
      kill -0 "$pid" 2>/dev/null && falla "el front (PID $pid) no se frenó"
    else
      echo "    el front no estaba corriendo"
    fi
    rm -f "$VITE_PID"
  else
    echo "    el front no estaba levantado por este script"
  fi
}

correr_bi() {  # correr_bi <descripción> <comando>: en un contenedor efímero contra lisogen_bi
  paso "$1"
  "${DC[@]}" run --rm --no-deps -T "${MOCKS[@]}" api sh -c "$GUARDA $2"
}

cmd_recargar() {
  verificar_postgres
  [ -z "$(contenedor_api)" ] || falla "la API del tablero está levantada (tiene conexiones a $BASE_BI). Corré primero: ./scripts/bi-demo.sh down"

  paso "Construyendo la imagen de la API"
  "${DC[@]}" build -q api

  paso "Recreando la base $BASE_BI"
  psql_pg -d postgres -c "DROP DATABASE IF EXISTS $BASE_BI" -c "CREATE DATABASE $BASE_BI"

  correr_bi "Migraciones" "alembic upgrade head"
  correr_bi "Seed de grabación" "python -m app.seed grabacion"
  correr_bi "Seed de BI (~600 Estudios)" "python -m app.seed bi"
  correr_bi "Rol de lectura bi_reader" "python -m app.etl.lector"
  correr_bi "ETL con corte $CORTE" "BI_FUENTE_URL=\"\$DATABASE_URL\" python -m app.etl --corte $CORTE"
  echo
  echo "Listo. Para ver el tablero: ./scripts/bi-demo.sh up"
}

case "${1:-}" in
  up) cmd_up ;;
  down) cmd_down ;;
  recargar) cmd_recargar ;;
  *)
    echo "Uso: $0 {up|down|recargar}" >&2
    exit 2
    ;;
esac
