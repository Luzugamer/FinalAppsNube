from types import SimpleNamespace

import pyotp
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api.routes.auth import require_mfa_transport
from app.core.config import settings
from app.services.auth_sessions import valid_session
from app.services.errors import OperationError
from app.services.mfa_crypto import decrypt_secret, encrypt_secret, recovery_codes, recovery_hash, totp_step

pytestmark = pytest.mark.unit
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # gitleaks:allow -- public RFC 6238 test vector


@pytest.mark.parametrize("timestamp,code", [(59, "287082"), (1111111109, "081804"),
    (1111111111, "050471"), (1234567890, "005924"), (2000000000, "279037"), (20000000000, "353130")])
def test_six_digit_totp_matches_rfc6238_vectors(timestamp, code):
    assert totp_step(RFC_SECRET, code, timestamp, -1) == timestamp // 30


@pytest.mark.parametrize("offset,accepted", [(-60, False), (-30, True), (0, True), (30, True), (60, False)])
def test_totp_has_only_one_step_of_clock_tolerance(offset, accepted):
    timestamp = 1700000010
    code = pyotp.TOTP(RFC_SECRET).at(timestamp + offset)
    assert (totp_step(RFC_SECRET, code, timestamp, -1) is not None) == accepted


@pytest.mark.parametrize("code", ["", "12345", "1234567", "12a456", "１２３４５６"])
def test_totp_rejects_non_six_ascii_digit_input(code):
    assert totp_step(RFC_SECRET, code, 1700000010, -1) is None


def test_totp_counter_prevents_reuse_and_time_rollback():
    timestamp = 1700000010
    step = timestamp // 30
    assert totp_step(RFC_SECRET, pyotp.TOTP(RFC_SECRET).at(timestamp), timestamp, step) is None
    assert totp_step(RFC_SECRET, pyotp.TOTP(RFC_SECRET).at(timestamp - 30), timestamp, step) is None


def test_secret_encryption_is_randomized_authenticated_and_bound_to_user():
    encrypted = encrypt_secret(8, RFC_SECRET)
    assert encrypted != encrypt_secret(8, RFC_SECRET) and RFC_SECRET not in encrypted
    assert decrypt_secret(8, encrypted) == RFC_SECRET
    with pytest.raises(OperationError) as error:
        decrypt_secret(9, encrypted)
    assert error.value.status_code == 503


def test_missing_or_wrong_server_key_does_not_downgrade_mfa(monkeypatch):
    from pydantic import SecretStr
    encrypted = encrypt_secret(8, RFC_SECRET)
    monkeypatch.setattr(settings, "MFA_ENCRYPTION_KEY", SecretStr("22" * 32))
    with pytest.raises(OperationError):
        decrypt_secret(8, encrypted)
    monkeypatch.setattr(settings, "MFA_ENCRYPTION_KEY", SecretStr(""))
    with pytest.raises(OperationError):
        encrypt_secret(8, RFC_SECRET)


def test_recovery_codes_are_random_account_scoped_hashes():
    codes, hashes = recovery_codes(8)
    assert len(codes) == len(set(codes)) == len(hashes) == len(set(hashes)) == 10
    assert all(len(code.replace("-", "")) == 32 and code not in hashes for code in codes)
    assert recovery_hash(8, codes[0].lower()) == hashes[0]
    assert recovery_hash(9, codes[0]) != hashes[0]
    assert recovery_hash(8, "not-a-recovery-code") is None


@pytest.mark.parametrize("claims,accepted", [
    ({"ver": 2, "mfa": True, "token_use": "access"}, True),
    ({"ver": 1, "mfa": True}, False), ({"ver": 2}, False),
    ({"ver": 2, "mfa": "true"}, False), ({"ver": True, "mfa": True}, False),
    ({"ver": 2, "mfa": True, "token_use": "mfa_challenge"}, False),
])
def test_only_verified_current_access_tokens_are_sessions(claims, accepted):
    assert valid_session(SimpleNamespace(), SimpleNamespace(auth_version=2, enabled=True), claims) == accepted


@pytest.mark.parametrize("environment,scheme,rejected", [("test", "http", False),
    ("development", "http", False), ("production", "http", True), ("production", "https", False)])
def test_production_factor_exchange_requires_https(monkeypatch, environment, scheme, rejected):
    monkeypatch.setattr(settings, "APP_ENV", environment)
    request = Request({"type": "http", "scheme": scheme, "headers": [], "path": "/auth/mfa"})
    if rejected:
        with pytest.raises(HTTPException) as error:
            require_mfa_transport(request)
        assert error.value.status_code == 503
    else:
        require_mfa_transport(request)
