"""Genera las figuras y actualiza el registro de resultados del plan existente.

Fuente: exportaciones k6, observación de la VM y consultas de integridad.
No ejecuta nuevas pruebas ni altera los datos del sistema.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt


ROOT = Path(__file__).resolve().parents[3]
K6 = ROOT / "k6-sistec/k6/resultados/resultados"
APP = ROOT / "k6-sistec/k6/resultados/evidencias-app"
OUT = Path(__file__).resolve().parent
DOC = ROOT / "docs/pruebas/Plan_actualizado_rendimiento_multitenant_AWS.docx"
CASES = ["C01", "C02", "C03", "E01", "E02", "E03", "P01", "P02"]
NAMES = {
    "C01": "Acceso, permisos y panel por empresa",
    "C02": "Clientes, equipos y licencias aislados",
    "C03": "Órdenes y consumo de inventario",
    "E01": "Límite de capacidad con dos empresas",
    "E02": "Contención por último stock",
    "E03": "Cobros y numeración concurrentes",
    "P01": "Ingreso simultáneo al comenzar la jornada",
    "P02": "Lecturas repentinas y vecino ruidoso",
}
BLUE, ORANGE, GREEN, RED = "#1f5a89", "#cc6b24", "#29805a", "#b63a38"

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9.5, "axes.titlesize": 11,
    "axes.labelsize": 9, "figure.dpi": 150, "savefig.dpi": 180,
    "axes.spines.top": False, "axes.spines.right": False,
})


def file_for(code: str, suffix: str) -> Path:
    return next(K6.glob(f"{code}_*_{suffix}"))


def metric(d: dict, key: str, value: str, default=0):
    return d.get("metrics", {}).get(key, {}).get(value, default)


def read_case(code: str) -> dict:
    summary = json.loads(file_for(code, "summary.json").read_text(encoding="utf-8"))
    obs_path = next(APP.glob(f"observacion_{code.lower()}*.csv"))
    obs = pd.read_csv(obs_path)
    obs["epoch"] = pd.to_numeric(obs["epoch"])
    obs = obs.sort_values("epoch")
    obs["min"] = (obs["epoch"] - obs["epoch"].min()) / 60
    win10 = pd.read_csv(file_for(code, "ventanas_10s.csv"))
    win30 = pd.read_csv(file_for(code, "ventanas_30s.csv"))
    for win in (win10, win30):
        win["inicio_epoch"] = pd.to_numeric(win["inicio_epoch"], errors="coerce")
        win["solicitudes"] = pd.to_numeric(win["solicitudes"], errors="coerce").fillna(0)
        win["p95_ms"] = pd.to_numeric(win["p95_ms"], errors="coerce")
        win["muestras_latencia"] = pd.to_numeric(win["muestras_latencia"], errors="coerce").fillna(0)
        win["min"] = (win["inicio_epoch"] - obs["epoch"].min()) / 60
    ops = pd.read_csv(file_for(code, "operaciones.csv"))
    ops["solicitudes"] = pd.to_numeric(ops["solicitudes"], errors="coerce").fillna(0)
    ops["transacciones"] = pd.to_numeric(ops["transacciones"], errors="coerce").fillna(0)
    ops["errores_inesperados"] = pd.to_numeric(ops["errores_inesperados"], errors="coerce").fillna(0)
    ops["p95_ms"] = pd.to_numeric(ops["p95_ms"], errors="coerce")
    integrity = next(APP.glob(f"integridad_{code.lower()}*.txt")).read_text(encoding="utf-8-sig")
    return {"summary": summary, "obs": obs, "w10": win10, "w30": win30, "ops": ops, "integrity": integrity}


DATA = {code: read_case(code) for code in CASES}


def axis_style(ax):
    ax.grid(axis="y", color="#dddddd", alpha=.7, linewidth=.6)
    ax.set_axisbelow(True)


def save(fig, name: str):
    fig.savefig(OUT / name, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def overview(codes: list[str], title: str, name: str):
    fig, axes = plt.subplots(1, 2, figsize=(10.8, 3.4), constrained_layout=True)
    x = np.arange(len(codes))
    p95_login = [metric(DATA[c]["summary"], "http_req_duration{tipo:login}", "p(95)") / 1000 for c in codes]
    p95_read = [metric(DATA[c]["summary"], "http_req_duration{tipo:lectura}", "p(95)") / 1000 for c in codes]
    axes[0].bar(x - .18, p95_login, width=.36, color=BLUE, label="Login")
    axes[0].bar(x + .18, p95_read, width=.36, color=ORANGE, label="Lectura")
    axes[0].axhline(3, color=RED, linestyle="--", linewidth=1, label="Objetivo login: 3 s")
    axes[0].axhline(2, color=GREEN, linestyle=":", linewidth=1, label="Objetivo lectura: 2 s")
    axes[0].set_xticks(x, codes)
    axes[0].set_ylabel("p95 global (segundos)")
    axes[0].set_title("Tiempo de respuesta por caso")
    axis_style(axes[0]); axes[0].legend(loc="upper left", fontsize=7, ncol=2)
    requests = [metric(DATA[c]["summary"], "http_reqs", "count") for c in codes]
    errors = [100 * metric(DATA[c]["summary"], "unexpected_error", "value") for c in codes]
    axes[1].bar(x, requests, color=BLUE, alpha=.83)
    axes[1].set_xticks(x, codes)
    axes[1].set_ylabel("Solicitudes HTTP")
    axes[1].set_title("Volumen y fallos inesperados")
    for i, (req, err) in enumerate(zip(requests, errors)):
        axes[1].annotate(f"{req:,}\n{err:.1f}% fallos", (i, req),
                         xytext=(0, 4), textcoords="offset points", ha="center", fontsize=7)
    axes[1].set_ylim(0, max(requests) * 1.31)
    axis_style(axes[1])
    fig.suptitle(title, fontsize=13, fontweight="bold")
    save(fig, name)


def generic_case(code: str):
    d = DATA[code]
    timeline = raw_timeline(code)
    test_start = timeline["start"]
    fig, ax = plt.subplots(2, 2, figsize=(10.8, 6.1), constrained_layout=True)
    for company, color in (("A", BLUE), ("B", ORANGE)):
        bins = timeline["requests"][company]
        xs = sorted(bins)
        ax[0, 0].plot([(b * 10 + 5) / 60 for b in xs],
                      [bins[b] / 10 for b in xs], color=color,
                      linewidth=1.55, label=f"Empresa {company}")
    ax[0, 0].set_title("Solicitudes por segundo · intervalos únicos de 10 s")
    ax[0, 0].set_ylabel("RPS")
    ax[0, 0].legend(fontsize=8); axis_style(ax[0, 0])
    for company, color in (("A", BLUE), ("B", ORANGE)):
        bins = timeline["durations"][company]
        xs = sorted(b for b, values in bins.items() if len(values) >= 20)
        ax[0, 1].plot([(b * 30 + 15) / 60 for b in xs],
                      [np.percentile(bins[b], 95) / 1000 for b in xs],
                      color=color, marker="o", markersize=2.4,
                      linewidth=1.2, label=f"Empresa {company}")
    ax[0, 1].set_title("p95 de lecturas HTTP · intervalos de 30 s (n ≥ 20)")
    ax[0, 1].set_ylabel("Segundos")
    ax[0, 1].legend(fontsize=8); axis_style(ax[0, 1])
    o = d["obs"].copy()
    o["min"] = (o["epoch"] - test_start) / 60
    o = o[o["min"] >= 0]
    ax[1, 0].plot(o["min"], o["backend_cpu_pct"], color=BLUE, alpha=.77, label="Backend")
    ax[1, 0].plot(o["min"], o["postgres_cpu_pct"], color=ORANGE, alpha=.77, label="PostgreSQL")
    ax[1, 0].set_title("Uso de CPU de contenedores")
    ax[1, 0].set_ylabel("CPU (%)")
    ax[1, 0].legend(fontsize=8); axis_style(ax[1, 0])
    ax[1, 1].plot(o["min"], o["db_connections"], color=GREEN, label="Conexiones BD")
    ax[1, 1].set_ylabel("Conexiones")
    ax2 = ax[1, 1].twinx()
    ax2.plot(o["min"], o["host_mem_available_bytes"] / 2**30,
             color="#777777", linestyle="--", label="RAM disponible")
    ax2.set_ylabel("RAM disponible (GiB)")
    ax[1, 1].set_title("Conexiones PostgreSQL y memoria de VM")
    axis_style(ax[1, 1])
    handles, labels = ax[1, 1].get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax[1, 1].legend(handles+h2, labels+l2, fontsize=8)
    for a in ax[1]: a.set_xlabel("Minutos desde inicio de la ejecución k6")
    fig.suptitle(f"{code} · {NAMES[code]}", fontsize=13, fontweight="bold")
    save(fig, f"{code}_detalle.png")


def raw_timeline(code: str) -> dict:
    """Reconstruye ventanas no solapadas con los puntos originales de k6.

    Los CSV por fase contienen filas duplicadas para un mismo intervalo al
    cruzar límites de fase; además se ordenan alfabéticamente por fase.
    """
    events = []
    with file_for(code, "series.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            if '"type":"Point"' not in line or not ('"metric":"http_reqs"' in line or '"metric":"http_req_duration"' in line):
                continue
            point = json.loads(line)
            tags = point["data"].get("tags", {})
            company = tags.get("empresa")
            if company not in ("A", "B") or tags.get("fase") in ("preparacion", "verificacion"):
                continue
            if point["metric"] == "http_req_duration" and tags.get("tipo") != "lectura":
                continue
            epoch = datetime.fromisoformat(point["data"]["time"].replace("Z", "+00:00")).timestamp()
            events.append((epoch, company, point["metric"], float(point["data"]["value"])))
    starts = [epoch for epoch, _, metric_name, _ in events if metric_name == "http_reqs"]
    assert starts, f"{code}: no hay puntos HTTP de ejecución"
    start = min(starts)
    requests = {"A": defaultdict(float), "B": defaultdict(float)}
    durations = {"A": defaultdict(list), "B": defaultdict(list)}
    for epoch, company, metric_name, value in events:
        elapsed = max(0, epoch - start)
        if metric_name == "http_reqs":
            requests[company][int(elapsed // 10)] += value
        else:
            durations[company][int(elapsed // 30)].append(value)
    return {"start": start, "requests": requests, "durations": durations}


def stress_batch_case(code: str):
    d = DATA[code]
    fig, ax = plt.subplots(2, 2, figsize=(10.8, 6.1), constrained_layout=True)
    ops = d["ops"]
    rows = ops[(ops.operacion == "consumir_repuesto") & ops.fase.str.match(r"r\d+_b(5|10|20|40)_[AB]", na=False)].copy()
    rows["tamano"] = rows.fase.str.extract(r"_b(\d+)_").astype(int)
    accepted = rows.pivot_table(index="tamano", columns="empresa", values="transacciones", aggfunc="sum").fillna(0)
    x = np.arange(4)
    for offset, company, color in ((-.18, "A", BLUE), (.18, "B", ORANGE)):
        ax[0, 0].bar(x+offset, [accepted.loc[n, company] for n in (5, 10, 20, 40)],
                     width=.36, label=f"Empresa {company}", color=color)
    ax[0, 0].set_xticks(x, [5, 10, 20, 40]); ax[0, 0].set_xlabel("Intentos de A por lote")
    ax[0, 0].set_ylabel("Consumos aceptados en 6 rondas")
    ax[0, 0].set_title("Consumos aceptados por tamaño de lote")
    ax[0, 0].legend(fontsize=8); axis_style(ax[0, 0])
    for company, color in (("A", BLUE), ("B", ORANGE)):
        vals = [rows[(rows.tamano == n) & (rows.empresa == company)].p95_ms.median()/1000 for n in (5,10,20,40)]
        ax[0, 1].plot([5,10,20,40], vals, marker="o", color=color, label=f"Empresa {company}")
    ax[0, 1].set_xticks([5,10,20,40]); ax[0, 1].set_xlabel("Intentos de A por lote")
    ax[0, 1].set_ylabel("Mediana del p95 de cada lote (s)")
    ax[0, 1].set_title("Latencia del consumo bajo contención")
    ax[0, 1].legend(fontsize=8); axis_style(ax[0, 1])
    resources(ax, d["obs"])
    fig.suptitle(f"{code} · {NAMES[code]}", fontsize=13, fontweight="bold")
    save(fig, f"{code}_detalle.png")


def resources(ax, obs):
    ax[1, 0].plot(obs["min"], obs["backend_cpu_pct"], color=BLUE, label="Backend")
    ax[1, 0].plot(obs["min"], obs["postgres_cpu_pct"], color=ORANGE, label="PostgreSQL")
    ax[1, 0].set_title("Uso de CPU de contenedores")
    ax[1, 0].set_ylabel("CPU (%)"); ax[1, 0].set_xlabel("Minutos")
    ax[1, 0].legend(fontsize=8); axis_style(ax[1, 0])
    ax[1, 1].plot(obs["min"], obs["db_connections"], color=GREEN)
    ax[1, 1].set_title("Conexiones PostgreSQL")
    ax[1, 1].set_ylabel("Conexiones"); ax[1, 1].set_xlabel("Minutos")
    axis_style(ax[1, 1])


def stress_payment_case():
    code = "E03"; d = DATA[code]; ops = d["ops"]
    fig, ax = plt.subplots(2, 2, figsize=(10.8, 6.1), constrained_layout=True)
    payments = ops[(ops.operacion == "registrar_pago") & ops.fase.str.match(r"r\d+_pay_[AB]", na=False)].copy()
    invoices = ops[(ops.operacion == "emitir_comprobante") & ops.fase.str.match(r"r\d+_inv_[AB]", na=False)].copy()
    for rows in (payments, invoices): rows["ronda"] = rows.fase.str.extract(r"r(\d+)_").astype(int) + 1
    for company, color in (("A", BLUE), ("B", ORANGE)):
        p = payments[payments.empresa == company].sort_values("ronda")
        i = invoices[invoices.empresa == company].sort_values("ronda")
        ax[0, 0].plot(p.ronda, p.transacciones, marker="o", color=color, label=f"Pagos {company}")
        ax[0, 1].plot(i.ronda, i.errores_inesperados, marker="o", color=color, label=f"Emisión {company}")
    ax[0, 0].axhline(20, color=GREEN, linestyle="--", linewidth=1, label="20 previstos/empresa")
    ax[0, 0].set_title("Pagos aceptados por ronda")
    ax[0, 0].set_ylabel("Transacciones"); ax[0, 0].set_xlabel("Ronda")
    ax[0, 0].legend(fontsize=8); axis_style(ax[0, 0])
    ax[0, 1].set_title("Fallos inesperados al emitir comprobantes")
    ax[0, 1].set_ylabel("Solicitudes"); ax[0, 1].set_xlabel("Ronda")
    ax[0, 1].legend(fontsize=8); axis_style(ax[0, 1])
    resources(ax, d["obs"])
    fig.suptitle(f"{code} · {NAMES[code]}", fontsize=13, fontweight="bold")
    save(fig, f"{code}_detalle.png")


overview(CASES[:3], "Pruebas de carga · comparación de casos", "carga_resumen.png")
overview(CASES[3:6], "Pruebas de estrés · comparación de casos", "estres_resumen.png")
overview(CASES[6:], "Pruebas de pico · comparación de casos", "pico_resumen.png")
for case in ("C01", "C02", "C03", "E01", "P01", "P02"):
    generic_case(case)
stress_batch_case("E02")
stress_payment_case()
if "--figures-only" in sys.argv:
    print("Figuras PNG regeneradas; el documento no se modificó.")
    raise SystemExit(0)


def add_paragraph(doc, text, bold_prefix=None):
    p = doc.add_paragraph(style="Normal")
    p.paragraph_format.space_after = Pt(6)
    if bold_prefix and text.startswith(bold_prefix):
        p.add_run(bold_prefix).bold = True
        p.add_run(text[len(bold_prefix):])
    else:
        p.add_run(text)
    return p


def add_figure(doc, filename: str, caption: str):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(2)
    p.add_run().add_picture(str(OUT / filename), width=Cm(16.3))
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap.paragraph_format.space_after = Pt(10)
    run = cap.add_run(caption)
    run.italic = True
    run.font.size = Pt(9)


def add_heading(doc, title: str, level: int):
    p = doc.add_paragraph(title, style=f"Heading {level}")
    p.paragraph_format.keep_with_next = True
    return p


def add_type(doc, codes, title, graph):
    add_heading(doc, title, 2)
    add_figure(doc, graph, "Comparación general a partir de los resúmenes JSON de k6. El p95 global agrupa toda la ejecución y no sustituye los criterios por fase.")
    for code in codes:
        d = DATA[code]; s = d["summary"]; o = d["obs"]
        req = metric(s, "http_reqs", "count")
        rps = metric(s, "http_reqs", "rate")
        err = 100 * metric(s, "unexpected_error", "value")
        login = metric(s, "http_req_duration{tipo:login}", "p(95)") / 1000
        read = metric(s, "http_req_duration{tipo:lectura}", "p(95)") / 1000
        write = metric(s, "http_req_duration{tipo:escritura}", "p(95)") / 1000
        maxconn = int(o.db_connections.max())
        cpu = max(o.backend_cpu_pct.max(), o.postgres_cpu_pct.max())
        add_heading(doc, f"{code}. {NAMES[code]}", 3)
        line = (f"Se registraron {req:,} solicitudes ({rps:.2f} RPS de media), {err:.2f} % de fallos inesperados, "
                f"p95 global de login {login:.2f} s y de lectura {read:.2f} s. "
                f"La observación de la VM registró un máximo de {maxconn} conexiones a PostgreSQL "
                f"y {cpu:.1f} % de CPU en el contenedor más exigido.")
        if write > 0: line += f" El p95 global de escritura fue {write:.2f} s."
        add_paragraph(doc, line)
        if code == "C01":
            finding = "Los controles k6 terminaron sin fallos inesperados, fugas entre empresas ni iteraciones descartadas. La lectura y el login globales permanecieron por debajo de sus objetivos. La consulta SQL de integridad no mostró registros incompatibles."
        elif code == "C02":
            finding = "Las altas y consultas no registraron fallos inesperados; las lecturas y escrituras globales quedaron bajo sus objetivos. Los controles de aislamiento de k6 no informaron fugas y la conciliación SQL no mostró relaciones entre empresas."
        elif code == "C03":
            finding = "El consumo y las escrituras conservaron tiempos globales inferiores al objetivo; no hubo fallos inesperados. La verificación SQL no encontró stock negativo, diferencias entre stock y movimientos ni consumos sin salida equivalente."
        elif code == "E01":
            finding = "No se registraron errores inesperados ni infracciones de integridad. En el tramo máximo de 60 VU, el p95 de creación de órdenes por empresa llegó como máximo a 0.17 s; el ensayo no mostró un primer escalón fallido. Es un resultado de 15 min y no certifica capacidad sostenida a 60 VU."
        elif code == "E02":
            finding = "Los consumos aceptados respetaron el límite de stock en los lotes; la consulta SQL no halló stock negativo ni diferencias con los movimientos. El login global llegó a 4.29 s de p95 y superó el objetivo de 3 s, aunque no hubo errores inesperados registrados."
        elif code == "E03":
            finding = "Resultado no conforme: 11.55 % de fallos inesperados, 90 infracciones de integridad señaladas por k6 y 43 órdenes sobrepagadas confirmadas por SQL (20 en A, 23 en B). El login global llegó a 10.60 s de p95. Las consultas SQL restantes no detectaron comprobantes duplicados por orden ni referencias entre empresas; el sobrepago impide aceptar el caso."
        elif code == "P01":
            finding = "No hubo fallos inesperados ni fugas registradas, pero el p95 global de login fue 6.28 s y superó el objetivo de 3 s. En la subida a 60 VU, la lectura de B alcanzó 4.02 s de p95, frente a 0.02 s en la base; durante la recuperación agregada bajó a 0.02 s. Deben comprobarse por separado las tres ventanas de 20 s de cada pulso antes de declarar recuperado el SLO."
        else:
            finding = "No hubo fallos inesperados ni fugas registradas. En B, el p95 de lectura fue 0.033 s en base, 0.021 s durante los picos de 40 VU de A y 0.025 s durante los de 60 VU; en las recuperaciones agregadas fue 0.016 y 0.019 s. No se aprecia degradación agregada de B, aunque el criterio de tres ventanas de 20 s debe verificarse por pulso."
        add_paragraph(doc, finding)
        if code == "E03":
            add_paragraph(doc, "El reporte SQL lista las 43 órdenes con total S/ 100 y pagado S/ 160; no se trata solo de una alerta de k6. Es una falla de concurrencia del cobro que debe corregirse y repetirse antes de dar por válida esta capacidad.")
        add_figure(doc, f"{code}_detalle.png",
                   f"{code}: series de k6 y observación de contenedores/VM. Las curvas de p95 de lectura HTTP por 30 s solo incluyen ventanas con ≥20 muestras; los gráficos de lotes y rondas usan el CSV de operaciones.")


doc = Document(DOC)
assert any(p.text.strip() == "REGISTRO DE RESULTADOS" for p in doc.paragraphs)
if any("Resultados observados de la campaña" in p.text for p in doc.paragraphs):
    # Las once figuras de la sección son las últimas imágenes insertadas.
    # Solo se sustituyen las seis series temporales corregidas.
    offsets = {"C01": -10, "C02": -9, "C03": -8,
               "E01": -6, "P01": -2, "P02": -1}
    assert len(doc.inline_shapes) >= 11
    for code, offset in offsets.items():
        r_id, _ = doc.part.get_or_add_image(str(OUT / f"{code}_detalle.png"))
        shape = doc.inline_shapes[offset]
        shape._inline.graphic.graphicData.pic.blipFill.blip.embed = r_id
    doc.save(DOC)
    print("Figuras PNG regeneradas y seis series temporales sustituidas en el documento.")
    raise SystemExit(0)
add_heading(doc, "Resultados observados de la campaña", 2)
add_paragraph(doc, "Se analizaron ocho ejecuciones con resultados completos: C01–C03, E01–E03 y P01–P02. La novena prueba prevista no se ejecutó y no se le asignan métricas ni conclusión. Cada caso cuenta con resumen y series de k6, observación de recursos de la VM y una verificación SQL posterior. Las figuras comparan empresas A y B cuando la serie lo permite; los porcentajes de error corresponden a fallos inesperados definidos por los scripts, no a rechazos de negocio previstos.")
add_paragraph(doc, "Criterio de lectura. Las comparativas de p95 y RPS globales permiten situar cada caso; los SLO definidos por ventanas, niveles, lotes o rondas deben evaluarse en esas unidades. Las ventanas con menos de 20 muestras no se grafican como percentiles interpretables. CPU de contenedores y memoria disponible provienen de la observación de la VM, no de k6.")
add_type(doc, CASES[:3], "Resultados de carga", "carga_resumen.png")
add_type(doc, CASES[3:6], "Resultados de estrés", "estres_resumen.png")
add_type(doc, CASES[6:], "Resultados de pico", "pico_resumen.png")
add_heading(doc, "Lectura general y trazabilidad", 2)
add_paragraph(doc, "Los tres casos de carga no registraron fallos inesperados ni inconsistencias en las consultas SQL. En estrés, E02 conservó la integridad del stock pero incumplió el objetivo global de login, y E03 expuso sobrepagos reales y errores inesperados bajo concurrencia. En pico, P01 degradó el login, mientras P02 mantuvo tiempos globales bajos; la recuperación y el efecto de vecino ruidoso se evalúan por ventana, no solo con promedios de toda la prueba.")
add_paragraph(doc, "Las fuentes se conservan en k6-sistec/k6/resultados/resultados (archivos *_summary.json, *_operaciones.csv y *_ventanas_*.csv) y k6-sistec/k6/resultados/evidencias-app (observacion_*.csv e integridad_*.txt). Las figuras PNG y el script para regenerarlas están en docs/pruebas/graficos-resultados/. La evidencia de E03 contiene el listado exacto de las órdenes sobrepagadas.")
doc.save(DOC)
print(f"Actualizado: {DOC}")
print("Figuras:", len(list(OUT.glob("*.png"))))
