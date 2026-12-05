import test from "node:test";
import assert from "node:assert/strict";
import { shouldEndSession } from "../src/utils/auth-session.js";

function failure(url, status = 401, authorization) {
  return { response: { status }, config: { url, headers: { Authorization: authorization } } };
}

test("invalid password or MFA code keeps the authentication form available", () => {
  assert.equal(shouldEndSession(failure("/auth/login"), null), false);
  assert.equal(shouldEndSession(failure("/auth/mfa/verify-login"), null), false);
});

test("a late response using the old token cannot erase the renewed MFA session", () => {
  assert.equal(shouldEndSession(failure("/auth/me", 401, "Bearer old"), "new"), false);
  assert.equal(shouldEndSession(failure("/auth/me"), "new"), false);
});

test("rejection of the current token terminates that session", () => {
  assert.equal(shouldEndSession(failure("/auth/me", 401, "Bearer current"), "current"), true);
  assert.equal(shouldEndSession(failure("/auth/me"), null), true);
});

test("validation, expiry, throttling and availability errors do not log out", () => {
  for (const code of [400, 403, 409, 410, 422, 429, 503]) {
    assert.equal(shouldEndSession(failure("/auth/mfa/enrollment/start", code, "Bearer current"), "current"), false);
  }
});
