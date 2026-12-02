#!/usr/bin/env bash
# En VM app: bash scripts/observar.sh RUN_ID SEGUNDOS [INTERVALO=1]
set -euo pipefail
RUN_ID=${1:?uso: observar.sh RUN_ID SEGUNDOS [INTERVALO=1]}
TOTAL=${2:?faltan segundos}
INTERVALO=${3:-1}
[[ "$RUN_ID" =~ ^[a-zA-Z0-9_-]+$ && "$TOTAL" =~ ^[0-9]+$ && "$INTERVALO" =~ ^[0-9]+$ ]] || exit 2
(( INTERVALO > 0 )) || exit 2
PG_USER=${POSTGRES_USER:-sistec_user}
PG_DB=${POSTGRES_DB:-sistec_db}
OUT="observacion_${RUN_ID}_$(date -u +%Y%m%dT%H%M%SZ).csv"
echo 'utc,epoch,backend_cpu_pct,backend_mem_bytes,postgres_cpu_pct,postgres_mem_bytes,frontend_cpu_pct,frontend_mem_bytes,host_mem_available_bytes,disk_free_bytes,disk_free_pct,db_connections,db_active,db_idle,db_idle_in_transaction,db_lock_waits,db_oldest_idle_tx_seconds,db_oldest_lock_wait_seconds' > "$OUT"
finish=$(( $(date +%s) + TOTAL ))
while (( $(date +%s) < finish )); do
  now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  epoch=$(date +%s)
  stats=$(docker stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}' 2>/dev/null || true)
  field() { echo "$stats" | awk -F, -v n="$1" -v c="$2" '$1==n {gsub(/[ %]/,"",$c); if(c==3){split($c,a,"/");print a[1]} else print $c;exit}'; }
  bytes() { awk -v v="$1" 'BEGIN {if(v==""){print "";exit} n=v+0;
    if(v~/GiB/)n*=1073741824;else if(v~/MiB/)n*=1048576;
    else if(v~/KiB/)n*=1024;else if(v~/GB/)n*=1000000000;
    else if(v~/MB/)n*=1000000;else if(v~/kB/)n*=1000;
    printf "%.0f",n}'; }
  db=$(docker exec sistec_postgres psql -U "$PG_USER" -d "$PG_DB" -At -F, -c "
    SELECT count(*), count(*) FILTER (WHERE state='active'),
      count(*) FILTER (WHERE state='idle'),
      count(*) FILTER (WHERE state='idle in transaction'),
      count(*) FILTER (WHERE wait_event_type='Lock'),
      COALESCE(max(extract(epoch FROM clock_timestamp()-state_change))
        FILTER (WHERE state='idle in transaction'),0)::int,
      COALESCE(max(extract(epoch FROM clock_timestamp()-query_start))
        FILTER (WHERE wait_event_type='Lock'),0)::int
    FROM pg_stat_activity WHERE datname=current_database();" 2>/dev/null || echo ',,,,,,')
  available=$(awk '/MemAvailable:/ {print $2*1024}' /proc/meminfo)
  disk=$(df -P -B1 / | awk 'NR==2 {printf "%s,%.2f", $4,100*$4/$2}')
  printf '%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s\n' "$now" "$epoch" \
    "$(field sistec_backend 2)" "$(bytes "$(field sistec_backend 3)")" \
    "$(field sistec_postgres 2)" "$(bytes "$(field sistec_postgres 3)")" \
    "$(field sistec_web 2)" "$(bytes "$(field sistec_web 3)")" \
    "$available" "$disk" "$db" >> "$OUT"
  sleep "$INTERVALO"
done
echo "$OUT"
