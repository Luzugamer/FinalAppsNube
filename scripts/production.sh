#!/usr/bin/env bash
# Explicit deployment steps. No command implicitly initializes or resets PostgreSQL.
set -euo pipefail
repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
action="${1:-}"
env_file="${2:-}"
profile="${3:-none}"
observer_env="${4:-}"
case "$action" in validate|build|initialize|up|restart|status|logs|down) ;; *)
  echo 'Usage: production.sh {validate|build|initialize|up|restart|status|logs|down} /absolute/production.env [none|monitoring|elk|all] [/absolute/observers.env]' >&2
  exit 2;;
esac
if [[ "$env_file" != /* || ! -f "$env_file" || "$env_file" == "$repo_dir/"* ]]; then
  echo 'Use an existing configuration file outside the repository, with an absolute path.' >&2
  exit 2
fi
case "$profile" in none|monitoring|elk|all) ;; *) echo 'Unknown observer profile.' >&2; exit 2;; esac
compose=(docker compose --env-file "$env_file")
if [[ -n "$observer_env" ]]; then
  if [[ "$observer_env" != /* || ! -f "$observer_env" || "$observer_env" == "$repo_dir/"* ]]; then
    echo 'Use an absolute observer configuration path outside the repository.' >&2; exit 2
  fi
  compose+=(--env-file "$observer_env")
fi
compose+=(-p sistec-production -f "$repo_dir/compose.production.yml")
if [[ "$profile" == monitoring || "$profile" == all ]]; then
  compose+=(-f "$repo_dir/compose.observability.yml")
else
  export SISTEC_METRICS_TOKEN=''
fi
if [[ "$profile" == elk || "$profile" == all ]]; then
  compose+=(-f "$repo_dir/compose.elk.yml")
else
  export SISTEC_LOG_INGEST_URL='' SISTEC_LOG_INGEST_TOKEN=''
fi
"${compose[@]}" config --quiet
case "$action" in
  validate) echo 'Production configuration is valid.';;
  build) "${compose[@]}" build backend gateway;;
  initialize) "${compose[@]}" --profile initialize run --rm --no-deps initialize;;
  up)
    "${compose[@]}" up -d --wait redis
    "${compose[@]}" up -d --no-deps --wait --wait-timeout 180 --scale backend=2 backend gateway
    if [[ "$profile" == monitoring || "$profile" == all ]]; then
      "${compose[@]}" --profile monitoring up -d --wait prometheus grafana node-exporter
    fi
    if [[ "$profile" == elk || "$profile" == all ]]; then
      "${compose[@]}" --profile elk up -d --build --wait --wait-timeout 360 logstash kibana
      "${compose[@]}" --profile elk-setup run --rm --no-deps kibana-setup
    fi;;
  restart) "${compose[@]}" restart backend gateway;;
  status) "${compose[@]}" --profile '*' ps --all;;
  logs) "${compose[@]}" --profile '*' logs --tail 100;;
  down) "${compose[@]}" --profile '*' down;;
esac
