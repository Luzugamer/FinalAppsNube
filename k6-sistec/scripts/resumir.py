#!/usr/bin/env python3
"""Resume la salida JSONL de k6 por empresa, operación, fase y ventanas."""
import csv
import json
import math
import sys
from collections import defaultdict
from datetime import datetime


def percentile(values, p):
    if not values:
        return ""
    a = sorted(values)
    pos = (len(a) - 1) * p / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    return round(a[lo] + (a[hi] - a[lo]) * (pos - lo), 2)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("Uso: resumir.py RESULTADO_series.jsonl PREFIJO_SALIDA")
    path, prefix = sys.argv[1:]
    groups = defaultdict(lambda: {"lat": [], "requests": 0, "transactions": 0, "errors": 0,
                                  "bytes_in": 0, "bytes_out": 0})
    fresh = lambda: {"requests": 0, "transactions": 0, "errors": 0,
                     "bytes_in": 0, "bytes_out": 0, "lat": []}
    windows = {seconds: defaultdict(fresh) for seconds in (1, 10, 20, 30, 60, 100, 120, 150)}
    with open(path, encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            if event.get("type") != "Point":
                continue
            metric, data = event.get("metric"), event.get("data", {})
            tags = data.get("tags") or {}
            stamp = data.get("time")
            if not stamp:
                continue
            sec = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
            case = tags.get("caso", "")
            tenant = tags.get("empresa", "")
            phase = tags.get("fase", "")
            op = tags.get("operacion", "")
            if not case:
                continue
            key = (case, tenant, phase, op)
            group = groups[key]
            current = [bucket[(case, tenant, phase, int(sec // seconds) * seconds)]
                       for seconds, bucket in windows.items()]
            val = data.get("value", 0)
            if metric == "http_reqs":
                group["requests"] += val
                for window in current:
                    window["requests"] += val
            elif metric == "business_transactions":
                group["transactions"] += val
                for window in current:
                    window["transactions"] += val
            elif metric == "http_req_duration":
                group["lat"].append(val)
                for window in current:
                    window["lat"].append(val)
            elif metric == "unexpected_error":
                group["errors"] += val
                for window in current:
                    window["errors"] += val
            elif metric == "data_received":
                group["bytes_in"] += val
                for window in current:
                    window["bytes_in"] += val
            elif metric == "data_sent":
                group["bytes_out"] += val
                for window in current:
                    window["bytes_out"] += val
    with open(prefix + "_operaciones.csv", "w", newline="", encoding="utf-8") as out:
        w = csv.writer(out)
        w.writerow(["caso", "empresa", "fase", "operacion", "solicitudes", "transacciones",
                    "errores_inesperados", "bytes_recibidos", "bytes_enviados",
                    "muestras_latencia", "p95_interpretable",
                    "p50_ms", "p90_ms", "p95_ms", "p99_ms"])
        for key, v in sorted(groups.items()):
            w.writerow([*key, v["requests"], v["transactions"], v["errors"],
                        v["bytes_in"], v["bytes_out"], len(v["lat"]),
                        len(v["lat"]) >= 20,
                        *[percentile(v["lat"], p) for p in (50, 90, 95, 99)]])
    for seconds, bucket in windows.items():
        with open(prefix + f"_ventanas_{seconds}s.csv", "w", newline="", encoding="utf-8") as out:
            w = csv.writer(out)
            w.writerow(["caso", "empresa", "fase", "inicio_epoch", "solicitudes",
                        "rps", "transacciones", "tps", "errores_inesperados",
                        "mbps_recibidos", "mbps_enviados", "muestras_latencia",
                        "p95_interpretable",
                        "p50_ms", "p90_ms", "p95_ms", "p99_ms"])
            for key, v in sorted(bucket.items()):
                w.writerow([*key, v["requests"], round(v["requests"] / seconds, 3),
                            v["transactions"], round(v["transactions"] / seconds, 3),
                            v["errors"], round(v["bytes_in"] / seconds / 1048576, 4),
                            round(v["bytes_out"] / seconds / 1048576, 4),
                            len(v["lat"]), len(v["lat"]) >= 20,
                            *[percentile(v["lat"], p) for p in (50, 90, 95, 99)]])
    print(prefix + "_operaciones.csv")
    for seconds in windows:
        print(prefix + f"_ventanas_{seconds}s.csv")


if __name__ == "__main__":
    main()
