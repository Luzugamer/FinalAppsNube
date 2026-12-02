#!/usr/bin/env python3
"""Prepara exclusivamente datos de prueba mediante la API; no toca PostgreSQL."""
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

CASES = {f"{group}{n:02d}" for group in "CEPR" for n in range(1, 5)}
ROOT = Path(__file__).resolve().parent


def required(name):
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"Falta la variable {name}")
    return value


def request(base, method, path, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            raw = res.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as err:
        detail = err.read(1000).decode(errors="replace")
        raise RuntimeError(f"{method} {path}: HTTP {err.code}: {detail}") from err


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in CASES:
        raise SystemExit("Uso: python3 preparar.py C01 RUN_ID (C01-C04, E01-E04, P01-P04, R01-R04)")
    case = sys.argv[1]
    run = re.sub(r"[^a-z0-9]", "", sys.argv[2].lower())[:12]
    if len(run) < 4:
        raise SystemExit("RUN_ID debe contener al menos cuatro caracteres alfanuméricos.")
    base = required("BASE_URL").rstrip("/")
    super_email = required("SUPERADMIN_EMAIL")
    super_pass = required("SUPERADMIN_PASS")
    test_pass = required("TEST_PASS")
    output = ROOT / "k6" / "fixtures" / f"{case}_{run}.json"
    if output.exists():
        raise SystemExit(f"Ya existe {output}; use un RUN_ID nuevo.")
    root_token = request(base, "POST", "/api/auth/login",
                         {"email": super_email, "password": super_pass})["access_token"]
    roles = request(base, "GET", "/api/users/roles", token=root_token)
    role_ids = {x["nombre"]: x["id"] for x in roles}
    for name in ("ADMIN", "TECNICO", "VENDEDOR"):
        if name not in role_ids:
            raise RuntimeError(f"Falta el rol {name}")
    result = {"case": case, "run": run, "base": base, "tenants": {}}
    for label in ("A", "B"):
        suffix = f"{run}{label.lower()}"
        admin_email = f"k6admin{suffix}@example.com"
        company = request(base, "POST", "/api/companies/", {
            "nombre": f"K6 {case} {suffix}", "ruc_documento": f"K6{suffix}",
            "limite_usuarios": 20, "admin_nombre": f"K6 admin {label}",
            "admin_email": admin_email, "admin_password": test_pass,
        }, root_token)
        cid = company["id"]
        admin_token = request(base, "POST", "/api/auth/login",
                              {"email": admin_email, "password": test_pass})["access_token"]
        accounts = {"admin": admin_email}
        for role, key in (("TECNICO", "tecnico"), ("VENDEDOR", "vendedor")):
            email = f"k6{key}{suffix}@example.com"
            request(base, "POST", "/api/users/", {
                "nombre": f"K6 {key} {label}", "email": email,
                "password": test_pass, "rol_id": role_ids[role],
            }, admin_token)
            accounts[key] = email
        data = {"id": cid, "accounts": accounts, "clients": [], "equipment": [],
                "services": [], "products": [], "invoices": [], "licenses": [],
                "race": {}, "reserved": {}}
        result["tenants"][label] = data

        # El tamaño se define por caso; no se usa un único fixture genérico.
        client_counts = {
            "C01": (50, 70), "C02": (50, 70), "C03": (20, 20),
            "C04": (30, 30), "E01": (50, 50), "E02": (1, 1),
            "E03": (1, 1), "E04": (50, 50), "P01": (100, 100),
            "P02": (100, 100), "P03": (50, 50), "P04": (20, 20),
            "R01": (50, 50), "R02": (50, 50), "R03": (1, 1),
            "R04": (50, 50),
        }
        count = client_counts[case][0 if label == "A" else 1]
        for i in range(count):
            client = request(base, "POST", "/api/clients/", {
                "nombres": "Prueba", "apellidos": f"{case} {suffix} {i}",
                "documento": f"K6{suffix[:10]}{i:06d}", "telefono": "999111222",
            }, admin_token)
            data["clients"].append(client["id"])
            if case in ("C02", "P03"):
                equipment = request(base, "POST", "/api/equipment/", {
                    "cliente_id": client["id"], "tipo": "Laptop",
                    "marca": "K6", "modelo": "Prueba",
                    "numero_serie": f"{suffix}-{i}",
                }, admin_token)
                data["equipment"].append(equipment["id"])
            if (i + 1) % 50 == 0:
                print(f"{label}: {i + 1} clientes", flush=True)

        product_counts = {"C03": 6, "E01": 6, "E02": 24, "P03": 2,
                          "P04": 9, "R01": 6, "R02": 6}
        product_code_suffix = run if case in ("C03", "E02") else suffix
        for i in range(product_counts.get(case, 0)):
            stock = (10 if case == "E02" else
                     10 if case == "R02" and i == 0 else
                     500 if case == "C03" else
                     5000 if case == "P03" else
                     2000 if case == "R01" else
                     1000)
            product = request(base, "POST", "/api/products/", {
                "nombre": f"K6 {case} {i}", "categoria": "Repuestos",
                "codigo": f"K6{product_code_suffix}{i:04d}", "stock": stock,
                "stock_minimo": 0, "precio_compra": 5, "precio_venta": 10,
            }, admin_token)
            data["products"].append(product["id"])

        counts = {"C01": 20, "C03": 20, "C04": 250, "E01": 300,
                  "P01": 100, "P02": 100, "P04": 20, "R01": 200,
                  "R02": 100, "R04": 90}
        for i in range(counts.get(case, 0)):
            service = request(base, "POST", "/api/services/", {
                "cliente_id": data["clients"][i % count],
                "tipo_servicio": "Reparación", "descripcion": f"K6 {case} {suffix} {i}",
                "monto": 100,
            }, admin_token)
            data["services"].append(service["id"])
            if (i + 1) % 50 == 0:
                print(f"{label}: {i + 1} órdenes", flush=True)

        if case in ("C02", "E04"):
            for i in range(12 if case == "C02" else 10):
                license_ = request(base, "POST", "/api/licenses/", {
                    "cliente_id": data["clients"][i],
                    "equipo_id": data["equipment"][i] if case == "C02" else None,
                    "categoria": "OFFICE", "nombre_producto": "K6 Office",
                    "clave_licencia": f"K6-{suffix}-{i}", "cantidad_dispositivos": 1,
                    "es_permanente": True,
                }, admin_token)
                data["licenses"].append(license_["id"])
        if case in ("C04", "P04"):
            invoice_count = 10 if case == "C04" else 20
            for i in range(invoice_count):
                sid = data["services"][i]
                if case == "P04":
                    for pid in data["products"]:
                        request(base, "POST", f"/api/services/{sid}/products",
                                {"producto_id": pid, "cantidad": 1}, admin_token)
                invoice = request(base, "POST", "/api/invoices/", {
                    "servicio_id": sid, "tipo_comprobante": "BOLETA",
                    "serie": f"K{i:06d}"[-10:],
                }, admin_token)
                data["invoices"].append(invoice["id"])
        if case == "E02":
            for round_ in range(6):
                for j, batch in enumerate((5, 10, 20, 40)):
                    services = []
                    for attempt in range(batch if label == "A" else 5):
                        service = request(base, "POST", "/api/services/", {
                            "cliente_id": data["clients"][0], "tipo_servicio": "Reparación",
                            "descripcion": f"K6 stock {round_}-{batch}-{attempt}", "monto": 0,
                        }, admin_token)
                        services.append(service["id"])
                    data["race"][f"{round_}_{batch}"] = {
                        "product": data["products"][round_ * 4 + j],
                        "services": services, "batch": batch,
                    }
        if case == "E03":
            # Seis rondas por empresa, 20 órdenes para pagos y 20 para comprobantes.
            for round_ in range(6):
                payments, invoices = [], []
                for i in range(20):
                    for target in (payments, invoices):
                        service = request(base, "POST", "/api/services/", {
                            "cliente_id": data["clients"][0],
                            "tipo_servicio": "Diagnóstico",
                            "descripcion": f"K6 {run} ronda {round_} {i}",
                            "monto": 100,
                        }, admin_token)
                        target.append(service["id"])
                data["race"][str(round_)] = {"payments": payments, "invoices": invoices}
        if case == "R02":
            data["reserved"]["payment_orders"] = data["services"][:20]
            data["reserved"]["stock_product"] = data["products"][0]
        if case == "R04":
            data["reserved"]["payment_orders"] = data["services"][:60]
            data["reserved"]["invoice_orders"] = data["services"][60:90]
        print(f"Empresa {label}: {count} clientes, {len(data['services'])} órdenes", flush=True)

    output.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    tmp = output.with_suffix(".tmp")
    tmp.write_text(payload, encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(output)
    print(output)


if __name__ == "__main__":
    main()
