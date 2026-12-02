#!/usr/bin/env bash
# En VM k6: BASE_URL, SUPERADMIN_EMAIL, SUPERADMIN_PASS y TEST_PASS deben estar exportadas.
set -euo pipefail
CASE=${1:?uso: ./ejecutar.sh C01 RUN_ID}
RUN_ID=${2:?falta RUN_ID}
MODE=${3:-}
[[ "$CASE" =~ ^(C0[1-4]|E0[1-4]|P0[1-4]|R0[1-4])$ ]] || exit 2
[[ -z "$MODE" || "$MODE" == '--prepared' ]] || { echo 'Modo inválido: use --prepared' >&2; exit 2; }
command -v python3 >/dev/null
command -v k6 >/dev/null
: "${BASE_URL:?falta BASE_URL (IP privada de la VM app)}"
: "${SUPERADMIN_EMAIL:?falta SUPERADMIN_EMAIL}"
: "${SUPERADMIN_PASS:?falta SUPERADMIN_PASS}"
: "${TEST_PASS:?falta TEST_PASS}"
cd "$(dirname "$0")"
umask 077
RUN_NORM=$(echo "$RUN_ID" | tr '[:upper:]' '[:lower:]' | tr -cd '[:alnum:]' | cut -c1-12)
if [[ "$MODE" == '--prepared' ]]; then
  [[ -s "k6/fixtures/${CASE}_${RUN_NORM}.json" ]] || {
    echo "Falta el fixture k6/fixtures/${CASE}_${RUN_NORM}.json" >&2
    exit 2
  }
else
  python3 preparar.py "$CASE" "$RUN_ID"
fi
mkdir -p k6/resultados
cd k6
FILE="resultados/${CASE}_${RUN_NORM}"
# JSONL conserva muestras por segundo; summary-export guarda agregados y umbrales.
set +e
k6 run --include-system-env-vars -e "FIXTURE=fixtures/${CASE}_${RUN_NORM}.json" \
  --summary-export "${FILE}_summary.json" --out "json=${FILE}_series.jsonl" \
  "${CASE,,}.js" 2>&1 | tee "${FILE}.log"
STATUS=${PIPESTATUS[0]}
set -e
if [[ -s "${FILE}_series.jsonl" ]]; then
  python3 ../scripts/resumir.py "${FILE}_series.jsonl" "${FILE}"
fi
exit "$STATUS"
