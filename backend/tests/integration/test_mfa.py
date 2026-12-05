from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from types import SimpleNamespace
import time

from fastapi.testclient import TestClient
from pydantic import SecretStr
import pyotp
import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.redis_client import get_redis
from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.main import app
from app.models.user_mfa import UserMfa
from app.services import mfa_challenges, mfa_service
from testing.baseline import PASSWORD, evidence, json_response
from testing.installation import live_api

pytestmark = [pytest.mark.integration, pytest.mark.mfa]


@pytest.fixture(scope="module")
def mfa_tenants(baseline_environment):
    result = {}
    for label in ("A", "B"):
        email = f"mfa-owner-{label.lower()}@example.com"
        company = json_response(baseline_environment.client.post("/api/companies/", headers=baseline_environment.superadmin.headers,
            json={"nombre": "MFA " + label, "admin_nombre": "MFA Owner", "admin_email": email,
                "admin_password": PASSWORD, "limite_usuarios": 200}), 201)
        result[label] = SimpleNamespace(id=company["id"], actor=baseline_environment.login(email))
    return result


@pytest.fixture
def account(baseline_environment, mfa_tenants, request, monkeypatch):
    identifier = sha256(request.node.nodeid.encode()).hexdigest()[:12]
    email = f"mfa-{identifier}@example.com"
    user = json_response(baseline_environment.client.post("/api/users/", headers=mfa_tenants["A"].actor.headers,
        json={"nombre": "MFA Test", "email": email, "password": PASSWORD, "rol_id": baseline_environment.roles["TECNICO"]}), 201)
    token = baseline_environment.login(email)
    clock = [int(time.time()) // 30 * 30 + 5]
    monkeypatch.setattr(mfa_service, "now", lambda: clock[0])
    return SimpleNamespace(client=baseline_environment.client, environment=baseline_environment, tenants=mfa_tenants,
        id=user["id"], email=email, headers=token.headers, clock=clock)


def enroll(account):
    return json_response(account.client.post("/api/auth/mfa/enrollment/start", headers=account.headers, json={"password": PASSWORD}))


def enable(account):
    pending = enroll(account)
    result = json_response(account.client.post("/api/auth/mfa/enrollment/confirm", headers=account.headers,
        json={"enrollment_id": pending["enrollment_id"], "code": pyotp.TOTP(pending["secret"]).at(account.clock[0])}))
    account.headers = {"Authorization": "Bearer " + result["token"]["access_token"]}
    account.secret = pending["secret"]
    account.codes = result["recovery_codes"]
    return result


def challenge(account):
    result = json_response(account.client.post("/api/auth/login", json={"email": account.email, "password": PASSWORD}))
    assert result["mfa_required"] and "access_token" not in result
    return result["challenge_id"]


def verify(account, identifier, code, recovery=False, client=None):
    return (client or account.client).post("/api/auth/mfa/verify-login", json={
        "challenge_id": identifier, "code": code, "use_recovery": recovery})


def test_default_accounts_keep_password_login_and_no_factor_is_enabled(account):
    result = json_response(account.client.get("/api/auth/mfa/status", headers=account.headers))
    assert result["enabled"] is False and result["available"] is True
    login = json_response(account.client.post("/api/auth/login", json={"email": account.email, "password": PASSWORD}))
    assert login["mfa_required"] is False and login["access_token"]


def test_inactive_password_login_preserves_existing_rejection(account):
    assert account.client.put(f"/api/users/{account.id}", headers=account.tenants["A"].actor.headers,
        json={"activo": False}).status_code == 200
    response = account.client.post("/api/auth/login", json={"email": account.email, "password": PASSWORD})
    assert response.status_code == 400 and response.json()["detail"] == "Usuario inactivo"


def test_enrollment_requires_password_confirmation_and_encrypts_redis_state(account):
    assert account.client.post("/api/auth/mfa/enrollment/start", headers=account.headers, json={"password": "wrong"}).status_code == 400
    assert account.client.post("/api/auth/mfa/enrollment/start", json={"password": PASSWORD}).status_code == 401
    pending = enroll(account)
    assert pyotp.parse_uri(pending["provisioning_uri"]).secret == pending["secret"]
    raw = get_redis().get(mfa_challenges.key("enrollment", pending["enrollment_id"]))
    assert pending["secret"] not in raw and pending["enrollment_id"] not in mfa_challenges.key("enrollment", pending["enrollment_id"])
    assert account.client.get("/api/auth/mfa/status", headers=account.headers).json()["enabled"] is False


def test_activation_revokes_old_sessions_and_never_exposes_seeds_or_hashes(account):
    old = dict(account.headers)
    result = enable(account)
    assert len(set(result["recovery_codes"])) == 10 and result["token"]["mfa_verified"]
    assert account.client.get("/api/auth/me", headers=old).status_code == 401
    assert account.client.get("/api/auth/me", headers=account.headers).status_code == 200
    with SessionLocal() as db:
        credential = db.get(UserMfa, account.id)
        assert credential.encrypted_secret and account.secret not in credential.encrypted_secret
        assert all(code not in credential.recovery_hashes for code in account.codes)
        assert credential.auth_version == 1
    status = account.client.get("/api/auth/mfa/status", headers=account.headers)
    assert "no-store" in status.headers["cache-control"]
    assert "secret" not in status.text and "hash" not in status.text


def test_password_only_challenge_is_not_an_access_token(account):
    enable(account)
    identifier = challenge(account)
    assert account.client.get("/api/auth/me", headers={"Authorization": "Bearer " + identifier}).status_code == 401
    bypass = create_access_token(account.id, "TECNICO", account.tenants["A"].id, auth_version=1)
    assert account.client.get("/api/auth/me", headers={"Authorization": "Bearer " + bypass}).status_code == 401


def test_correct_code_issues_access_only_once(account):
    enable(account)
    account.clock[0] += 30
    identifier = challenge(account)
    code = pyotp.TOTP(account.secret).at(account.clock[0])
    result = json_response(verify(account, identifier, code))
    assert result["mfa_verified"] is True
    assert verify(account, identifier, code).status_code == 409
    assert verify(account, challenge(account), code).status_code == 401


@pytest.mark.parametrize("offset", [-90, 90])
def test_expired_and_future_codes_are_rejected(account, offset):
    enable(account)
    code = pyotp.TOTP(account.secret).at(account.clock[0] + offset)
    assert verify(account, challenge(account), code).status_code == 401


def test_invalid_code_can_retry_but_five_attempts_exhaust_challenge(account):
    enable(account)
    identifier = challenge(account)
    for _ in range(5):
        assert verify(account, identifier, "not-an-otp").status_code == 401
    assert verify(account, identifier, "not-an-otp").status_code == 429


def test_expired_or_missing_challenges_cannot_be_used(account):
    enable(account)
    identifier = challenge(account)
    get_redis().delete(mfa_challenges.key("login", identifier))
    assert verify(account, identifier, "123456").status_code == 410


def test_recovery_code_is_single_use_and_allows_last_code_reenrollment(account):
    enable(account)
    with SessionLocal() as db:
        credential = db.get(UserMfa, account.id)
        credential.recovery_hashes = credential.recovery_hashes[:1]
        db.commit()
    code = account.codes[0]
    result = json_response(verify(account, challenge(account), code, True))
    assert result["mfa_verified"]
    account.headers = {"Authorization": "Bearer " + result["access_token"]}
    assert account.client.get("/api/auth/mfa/status", headers=account.headers).json()["recovery_remaining"] == 0
    assert verify(account, challenge(account), code, True).status_code == 401
    assert enroll(account)["provisioning_uri"]  # Fresh recovery proof permits replacing the lost device.


def test_two_challenges_cannot_spend_same_recovery_code(account):
    enable(account)
    identifiers = [challenge(account), challenge(account)]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda identifier: verify(account, identifier, account.codes[0], True), identifiers))
    assert sorted(r.status_code for r in results) == [200, 401]
    with SessionLocal() as db:
        assert len(db.get(UserMfa, account.id).recovery_hashes) == 9


def test_two_processes_cannot_reuse_same_totp_counter(account):
    account.clock[0] = int(time.time()) - 30
    enable(account)
    identifiers = [challenge(account), challenge(account)]
    code = pyotp.TOTP(account.secret).now()
    with live_api("mfa-worker-1", suite="integration") as first, live_api("mfa-worker-2", suite="integration") as second:
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(verify, account, identifier, code, False, client)
                for identifier, client in zip(identifiers, (first, second))]
            results = [future.result(timeout=10) for future in futures]
        assert sorted(r.status_code for r in results) == [200, 401]
        evidence("mfa-multiprocess", {"processes": [first.test_process_pid, second.test_process_pid],
            "statuses": sorted(r.status_code for r in results), "replay_rejected": True})


def test_user_and_company_cannot_confirm_someone_elses_enrollment(account):
    pending = enroll(account)
    payload = {"enrollment_id": pending["enrollment_id"], "code": pyotp.TOTP(pending["secret"]).at(account.clock[0])}
    assert account.client.post("/api/auth/mfa/enrollment/confirm", headers=account.tenants["B"].actor.headers, json=payload).status_code == 404
    assert account.client.post("/api/auth/mfa/enrollment/confirm", headers=account.tenants["A"].actor.headers, json=payload).status_code == 404
    assert account.client.post("/api/auth/mfa/enrollment/start", headers=account.headers,
        json={"password": PASSWORD, "user_id": account.tenants["B"].actor.id}).status_code == 422


def test_rotating_recovery_codes_revokes_previous_codes_and_sessions(account):
    enable(account)
    old_headers = dict(account.headers)
    old_codes = list(account.codes)
    result = json_response(account.client.post("/api/auth/mfa/recovery/regenerate", headers=account.headers, json={"password": PASSWORD}))
    account.headers = {"Authorization": "Bearer " + result["token"]["access_token"]}
    assert len(result["recovery_codes"]) == 10 and set(result["recovery_codes"]).isdisjoint(old_codes)
    assert account.client.get("/api/auth/me", headers=old_headers).status_code == 401
    assert verify(account, challenge(account), old_codes[0], True).status_code == 401


def test_disabling_requires_recent_second_factor_and_revokes_old_tokens(account):
    enable(account)
    account.clock[0] += 301
    assert account.client.post("/api/auth/mfa/disable", headers=account.headers, json={"password": PASSWORD}).status_code == 403
    before = dict(account.headers)
    result = json_response(account.client.post("/api/auth/mfa/disable", headers=account.headers,
        json={"password": PASSWORD, "code": pyotp.TOTP(account.secret).at(account.clock[0])}))
    assert result["enabled"] is False and result["recovery_codes"] == []
    assert account.client.get("/api/auth/me", headers=before).status_code == 401
    login = json_response(account.client.post("/api/auth/login", json={"email": account.email, "password": PASSWORD}))
    assert login["access_token"] and not login["mfa_required"]


def test_redis_failure_cannot_bypass_second_factor_or_break_password_only_login(account, monkeypatch):
    from redis.exceptions import ConnectionError
    def unavailable():
        raise ConnectionError("private-redis-secret")
    with monkeypatch.context() as patch:
        patch.setattr(mfa_challenges, "get_redis", unavailable)
        assert account.client.post("/api/auth/login", json={"email": account.email, "password": PASSWORD}).status_code == 200
    enable(account)
    with monkeypatch.context() as patch:
        patch.setattr(mfa_challenges, "get_redis", unavailable)
        response = account.client.post("/api/auth/login", json={"email": account.email, "password": PASSWORD})
        assert response.status_code == 503 and "access_token" not in response.text and "private-redis-secret" not in response.text


def test_failure_before_commit_keeps_recovery_code_and_no_success_audit(account):
    from test_transaction_atomicity import InjectedFailure, fail_insert, snapshot
    from app.models.audit import Audit
    enable(account)
    before = snapshot()
    identifier = challenge(account)
    with fail_insert(Audit):
        with pytest.raises(InjectedFailure):
            verify(account, identifier, account.codes[0], True)
    assert snapshot() == before
    with SessionLocal() as db:
        assert len(db.get(UserMfa, account.id).recovery_hashes) == 10
    assert verify(account, challenge(account), account.codes[0], True).status_code == 200


def test_expiration_while_waiting_for_user_lock_does_not_spend_factor(account, monkeypatch):
    from app.db.session import engine
    enable(account)
    account.clock[0] += 30
    monkeypatch.setattr(settings, "MFA_CHALLENGE_SECONDS", 2)
    identifier = challenge(account)
    code = pyotp.TOTP(account.secret).at(account.clock[0])
    with engine.connect() as gate:
        lock = gate.begin()
        gate.execute(text("SELECT id FROM users WHERE id=:id FOR UPDATE"), {"id": account.id})
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(verify, account, identifier, code)
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                raw = get_redis().get(mfa_challenges.key("login", identifier))
                if raw and json.loads(raw)["state"] == "VERIFYING":
                    break
                time.sleep(.02)
            else:
                lock.rollback()
                raise AssertionError("The verifier did not reach its claim before expiry")
            time.sleep(2.1)
            lock.rollback()
            assert future.result(timeout=5).status_code == 410
    with SessionLocal() as db:
        assert db.get(UserMfa, account.id).last_totp_step == account.clock[0] // 30 - 1


def test_two_confirmation_requests_create_one_factor_and_one_recovery_set(account):
    pending = enroll(account)
    body = {"enrollment_id": pending["enrollment_id"], "code": pyotp.TOTP(pending["secret"]).at(account.clock[0])}
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: account.client.post("/api/auth/mfa/enrollment/confirm", headers=account.headers, json=body), range(2)))
    assert sum(result.status_code == 200 for result in results) == 1
    assert all(result.status_code in (200, 401, 409) for result in results)
    with SessionLocal() as db:
        credential = db.get(UserMfa, account.id)
        assert credential.auth_version == 1 and len(credential.recovery_hashes) == 10
        assert db.execute(text("SELECT count(*) FROM audit_logs WHERE usuario_id=:id AND accion='MFA_ENABLED'"), {"id": account.id}).scalar_one() == 1


def test_password_reset_invalidates_pending_challenge_and_existing_token(account):
    enable(account)
    identifier = challenge(account)
    assert account.client.put(f"/api/users/{account.id}", headers=account.tenants["A"].actor.headers,
        json={"password": "Changed123!"}).status_code == 200
    assert account.client.get("/api/auth/me", headers=account.headers).status_code == 401
    account.clock[0] += 30
    assert verify(account, identifier, pyotp.TOTP(account.secret).at(account.clock[0])).status_code == 409


def test_suspended_company_cannot_complete_pending_second_factor(account):
    enable(account)
    identifier = challenge(account)
    company = account.tenants["A"].id
    try:
        assert account.client.patch(f"/api/companies/{company}/toggle-status", headers=account.environment.superadmin.headers).status_code == 200
        account.clock[0] += 30
        assert verify(account, identifier, pyotp.TOTP(account.secret).at(account.clock[0])).status_code == 403
    finally:
        assert account.client.patch(f"/api/companies/{company}/toggle-status", headers=account.environment.superadmin.headers).status_code == 200


def test_server_key_loss_never_returns_password_only_access(account, monkeypatch):
    enable(account)
    monkeypatch.setattr(settings, "MFA_ENCRYPTION_KEY", SecretStr(""))
    response = account.client.post("/api/auth/login", json={"email": account.email, "password": PASSWORD})
    assert response.status_code == 503 and "access_token" not in response.text


def test_global_superadmin_can_enable_factor_without_company(account):
    email = "global-" + account.email
    user = json_response(account.client.post("/api/users/", headers=account.environment.superadmin.headers, json={
        "nombre": "MFA Global", "email": email, "password": PASSWORD, "rol_id": account.environment.roles["SUPERADMIN"]}), 201)
    actor = account.environment.login(email)
    account.id, account.email, account.headers = user["id"], email, actor.headers
    result = enable(account)
    assert result["token"]["empresa_id"] is None and result["token"]["rol"] == "SUPERADMIN"


def test_factor_secrets_are_absent_from_operational_logs(account):
    from app.observability.logging import SafeJsonFormatter
    import logging
    events = []
    class Capture(logging.Handler):
        def emit(self, record):
            events.append(SafeJsonFormatter().format(record))
    handler = Capture()
    logger = logging.getLogger("sistec")
    logger.addHandler(handler)
    try:
        result = enable(account)
        raw = "\n".join(events)
        assert account.secret not in raw and all(code not in raw for code in result["recovery_codes"])
        assert result["token"]["access_token"] not in raw and PASSWORD not in raw
    finally:
        logger.removeHandler(handler)
