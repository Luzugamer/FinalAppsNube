import test from "node:test";
import assert from "node:assert/strict";
import { buildUserPermissions, hasModulePermission } from "../src/utils/permissions.js";

test("internal notices require explicit permission for company staff", () => {
  for (const rol of ["TECNICO", "VENDEDOR"]) {
    assert.equal(hasModulePermission({ rol }, "notificaciones", "crear"), false);
    assert.equal(hasModulePermission({ rol, permisos: { notificaciones: { crear: true } } }, "notificaciones", "crear"), true);
    assert.equal(hasModulePermission({ rol, permisos: { notificaciones: { crear: false } } }, "notificaciones", "crear"), false);
  }
});

test("administrators can register internal notices", () => {
  for (const rol of ["ADMIN", "SUPERADMIN"]) {
    assert.equal(hasModulePermission({ rol }, "notificaciones", "crear"), true);
  }
});

test("editing old permissions keeps notices denied unless explicitly granted", () => {
  assert.equal(buildUserPermissions({ servicios: { ver: true } }).notificaciones.crear, false);
  assert.equal(buildUserPermissions({ notificaciones: { crear: true } }).notificaciones.crear, true);
});
