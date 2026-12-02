#!/usr/bin/env bash
# Ejecutar en la VM app, desde ~/sistec/scripts, después de guardar la verificación.
set -euo pipefail

CASE=${1:?uso: bash scripts/limpiar_prueba.sh C01 RUN_ID}
RUN_ID=${2:?falta RUN_ID}
[[ "$CASE" =~ ^(C0[1-4]|E0[1-4]|P0[1-4]|R0[1-4])$ ]] || { echo 'Caso inválido' >&2; exit 2; }
[[ "$RUN_ID" =~ ^[a-z0-9]{4,12}$ ]] || { echo 'RUN_ID inválido' >&2; exit 2; }

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
PROJECT_DIR=$(cd -- "$SCRIPT_DIR/.." && pwd -P)
UPLOAD_ROOT=$(realpath -m -- "$PROJECT_DIR/data/uploads")
PG_USER=${POSTGRES_USER:-sistec_user}
PG_DB=${POSTGRES_DB:-sistec_db}

rows=$(docker exec -i sistec_postgres psql -U "$PG_USER" -d "$PG_DB" -At \
  -v ON_ERROR_STOP=1 -v "case=$CASE" -v "run_id=$RUN_ID" -f /dev/stdin <<'SQL'
SELECT id::text || ':' || nombre FROM companies
WHERE (nombre = 'K6 ' || :'case' || ' ' || :'run_id' || 'a'
       AND ruc_documento = 'K6' || :'run_id' || 'a')
   OR (nombre = 'K6 ' || :'case' || ' ' || :'run_id' || 'b'
       AND ruc_documento = 'K6' || :'run_id' || 'b')
ORDER BY id;
SQL
)
mapfile -t targets <<< "$rows"
if ((${#targets[@]} != 2)); then
  echo "Se esperaban dos empresas de prueba; encontradas: ${#targets[@]}. No se borró nada." >&2
  exit 2
fi

ids=()
for row in "${targets[@]}"; do
  id=${row%%:*}
  [[ "$id" =~ ^[0-9]+$ ]] || { echo 'ID de empresa inválido; no se borró nada.' >&2; exit 2; }
  ids+=("$id")
done
printf 'Empresas de prueba seleccionadas:\n%s\n' "${targets[@]}"

docker exec -i sistec_postgres psql -U "$PG_USER" -d "$PG_DB" \
  -v ON_ERROR_STOP=1 -v "case=$CASE" -v "run_id=$RUN_ID" \
  -f /dev/stdin < "$SCRIPT_DIR/limpiar_prueba.sql"

for id in "${ids[@]}"; do
  target=$(realpath -m -- "$UPLOAD_ROOT/$id")
  [[ "$target" == "$UPLOAD_ROOT/$id" && "$target" == "$UPLOAD_ROOT/"* ]] || {
    echo "Ruta de fotografías fuera del directorio permitido: $target" >&2
    exit 2
  }
  if [[ -d "$target" ]]; then
    rm -r -- "$target"
    echo "Fotografías eliminadas: $target"
  fi
done
echo "Limpieza terminada para $CASE/$RUN_ID."
