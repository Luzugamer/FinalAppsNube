"""Deterministic API fixtures for the isolated integration database only."""

from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path

from app.db.session import engine
from testing.safety import assert_test_database

PASSWORD = "Baseline123!"
PERMISSIONS = {
    "TECNICO": {
        "clientes": {"ver": True, "crear": True},
        "equipos": {"ver": True, "crear": True, "editar": True},
        "servicios": {"ver": True, "crear": True, "editar": True},
        "productos": {"ver": True}, "licencias": {"ver": True, "crear": True},
    },
    "VENDEDOR": {
        "clientes": {"ver": True, "crear": True, "editar": True},
        "equipos": {"ver": True, "crear": True},
        "servicios": {"ver": True, "crear": True},
        "productos": {"ver": True}, "pagos": {"ver": True, "crear": True},
        "comprobantes": {"ver": True, "crear": True},
        "licencias": {"ver": True, "crear": True},
    },
}


def evidence(name: str, data: dict) -> None:
    if not name.replace("-", "").replace("_", "").isalnum():
        raise ValueError("Invalid evidence name")
    target = Path(os.environ["TEST_REPORT_DIR"]) / "baseline"
    target.mkdir(parents=True, exist_ok=True)
    (target / f"{name}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8",
    )


def json_response(response, expected=200):
    assert response.status_code == expected, response.text
    return response.json()


@dataclass
class Actor:
    id: int
    email: str
    role: str
    token: str = field(repr=False)

    @property
    def headers(self):
        return {"Authorization": f"Bearer {self.token}"}


@dataclass
class Tenant:
    id: int
    label: str
    actors: dict[str, Actor]


class BaselineEnvironment:
    def __init__(self, client):
        assert_test_database(engine, "integration")
        self.client = client
        self.superadmin = self.login("superadmin@sistec.com", "SuperAdmin123!")
        roles = json_response(client.get("/api/users/roles", headers=self.superadmin.headers))
        self.roles = {role["nombre"]: role["id"] for role in roles}
        assert set(self.roles) == {"SUPERADMIN", "ADMIN", "TECNICO", "VENDEDOR"}
        self.tenants = {label: self._create_company(label) for label in ("A", "B")}
        evidence("companies-and-roles", {
            "superadmin": {"id": self.superadmin.id, "role": self.superadmin.role},
            "companies": {label: {
                "id": tenant.id,
                "actors": [{"id": a.id, "email": a.email, "role": a.role}
                           for a in tenant.actors.values()],
            } for label, tenant in self.tenants.items()},
            "note": "Passwords and JWTs are deliberately excluded",
        })

    def login(self, email, password=PASSWORD):
        data = json_response(self.client.post("/api/auth/login", json={
            "email": email, "password": password,
        }))
        return Actor(data["user_id"], data["email"], data["rol"], data["access_token"])

    def _create_company(self, label):
        email = f"baseline-admin-{label.lower()}@example.com"
        company = json_response(self.client.post("/api/companies/", headers=self.superadmin.headers, json={
            "nombre": f"Baseline Empresa {label}", "ruc_documento": f"BASELINE-{label}",
            "admin_nombre": f"Administrador {label}", "admin_email": email,
            "admin_password": PASSWORD, "limite_usuarios": 10,
        }), 201)
        actors = {"ADMIN": self.login(email)}
        for role in ("TECNICO", "VENDEDOR"):
            email = f"baseline-{role.lower()}-{label.lower()}@example.com"
            json_response(self.client.post("/api/users/", headers=actors["ADMIN"].headers, json={
                "nombre": f"{role} {label}", "email": email, "password": PASSWORD,
                "rol_id": self.roles[role], "permisos": PERMISSIONS[role],
            }), 201)
            actors[role] = self.login(email)
        return Tenant(company["id"], label, actors)

    def new_case(self, node_id):
        return BusinessCase(self, sha256(node_id.encode()).hexdigest()[:8], node_id)


class BusinessCase:
    def __init__(self, environment, case_id, node_id):
        self.environment = environment
        self.client = environment.client
        self.id = case_id
        self.series = "B" + case_id[:6].upper()
        self.records = {}
        for label, tenant in environment.tenants.items():
            headers = tenant.actors["ADMIN"].headers
            customer = json_response(self.client.post("/api/clients/", headers=headers, json={
                "nombres": f"Cliente {label}", "apellidos": "Baseline",
                "documento": f"BASE-{case_id}", "telefono": "999000001",
            }), 201)
            equipment = json_response(self.client.post("/api/equipment/", headers=headers, json={
                "cliente_id": customer["id"], "tipo": "Laptop", "marca": "Baseline",
                "modelo": "Modelo 1", "numero_serie": f"SER-{case_id}-{label}",
            }), 201)
            product = json_response(self.client.post("/api/products/", headers=headers, json={
                "nombre": "Repuesto baseline", "categoria": "Repuestos", "codigo": f"P-{case_id}",
                "stock": 10, "stock_minimo": 2, "precio_compra": 10, "precio_venta": 25,
            }), 201)
            self.records[label] = {"customer": customer, "equipment": equipment,
                                   "product": product, "orders": {}}
            for purpose in ("payment", "invoice"):
                self.make_order(label, purpose)
        evidence("fixture-" + case_id, {
            "case_id": case_id, "test": node_id, "series_shared_by_A_and_B": self.series,
            "inputs": {"service_base": "100.00", "stock": 10, "sale_price": "25.00"},
            "companies": {label: {
                "empresa_id": environment.tenants[label].id,
                "client_id": records["customer"]["id"],
                "equipment_id": records["equipment"]["id"],
                "product_id": records["product"]["id"],
                "orders": {k: v["id"] for k, v in records["orders"].items()},
            } for label, records in self.records.items()},
        })

    def actor(self, label, role="ADMIN"):
        return self.environment.tenants[label].actors[role]

    def make_order(self, label, purpose, amount=100):
        records = self.records[label]
        order = json_response(self.client.post("/api/services/", headers=self.actor(label).headers, json={
            "cliente_id": records["customer"]["id"], "equipo_id": records["equipment"]["id"],
            "usuario_responsable_id": self.actor(label, "TECNICO").id,
            "tipo_servicio": "Reparación", "descripcion": f"BASE {self.id} {purpose}", "monto": amount,
        }), 201)
        records["orders"][purpose] = order
        return order

    def invoice(self, label, purpose="invoice", series=None):
        return self.client.post("/api/invoices/", headers=self.actor(label).headers, json={
            "servicio_id": self.records[label]["orders"][purpose]["id"],
            "tipo_comprobante": "BOLETA", "serie": series or self.series,
        })
