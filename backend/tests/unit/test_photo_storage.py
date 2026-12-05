from pathlib import Path
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import ReadTimeoutError
from botocore.stub import Stubber
from fastapi.testclient import TestClient
import pytest

from app.core.config import settings
from app.infrastructure.photo_storage import LocalPhotos, S3Photos, validate_photo_storage_configuration
from app.main import app
from app.services.errors import OperationError
from app.services.photo_reference import validate_photo_url
from app.services.photos import PhotoStorageError, photo_parts

pytestmark = pytest.mark.unit
REFERENCE = "/static/uploads/12/" + "a" * 32 + ".jpg"
KEY = "photographs/12/" + "a" * 32 + ".jpg"
IMAGE = b"\xff\xd8\xfftest-photo"


@pytest.fixture
def client():
    return boto3.client("s3", region_name="us-east-1", aws_access_key_id="test-only",
        aws_secret_access_key="test-only", config=Config(signature_version="s3v4"))


def test_local_photo_round_trip_and_public_read(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PHOTO_STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "STATIC_DIR", str(tmp_path))
    store = LocalPhotos(tmp_path / "uploads")
    store.save(REFERENCE, IMAGE)
    assert Path(store.delivery(REFERENCE, "GET").location).read_bytes() == IMAGE
    with TestClient(app) as http:
        response = http.get(REFERENCE)
        assert response.status_code == 200 and response.content == IMAGE
        assert http.head(REFERENCE).status_code == 200
    store.delete(REFERENCE)
    store.delete(REFERENCE)
    with pytest.raises(OperationError):
        store.delivery(REFERENCE, "GET")


@pytest.mark.parametrize("reference", ["/etc/passwd", "/static/uploads/12/../secret", "/static/uploads/0/" + "a" * 32 + ".jpg",
    "/static/uploads/12/" + "a" * 32 + ".html", REFERENCE + "?other=1", REFERENCE.replace("12", "012", 1)])
def test_invalid_references_never_reach_a_store(reference):
    with pytest.raises(OperationError):
        photo_parts(reference)


def test_s3_put_is_conditional_encrypted_and_scoped_to_company(client):
    store = S3Photos(client, "test-photos", "photographs", 300)
    with Stubber(client) as stub:
        stub.add_response("put_object", {}, {"Bucket": "test-photos", "Key": KEY, "Body": IMAGE,
            "ContentType": "image/jpeg", "IfNoneMatch": "*", "ServerSideEncryption": "AES256", "CacheControl": "private, max-age=300"})
        store.save(REFERENCE, IMAGE)
        stub.assert_no_pending_responses()


def test_s3_links_expire_and_sign_the_exact_company_key(client):
    store = S3Photos(client, "test-photos", "photographs", 300)
    response = store.delivery(REFERENCE, "GET")
    query = parse_qs(urlsplit(response.location).query)
    assert response.redirect and KEY in response.location
    assert query["X-Amz-Expires"] == ["300"] and "X-Amz-Signature" in query
    assert store.delivery(REFERENCE, "HEAD").location != response.location


@pytest.mark.parametrize("code,status,safe", [("AccessDenied", 403, True), ("NoSuchBucket", 404, True),
    ("InternalError", 500, False), ("RequestTimeout", 400, False), ("PreconditionFailed", 412, False)])
def test_s3_errors_are_sanitized_and_preserve_uncertain_capture_claims(client, code, status, safe):
    with Stubber(client) as stub:
        stub.add_client_error("put_object", service_error_code=code, service_message="private-cloud-details", http_status_code=status)
        with pytest.raises(PhotoStorageError) as error:
            S3Photos(client, "test-photos", "photographs", 300).save(REFERENCE, IMAGE)
    assert error.value.safe_to_retry is safe
    assert "private-cloud-details" not in str(error.value)


def test_lost_s3_acknowledgement_is_not_reported_as_a_safe_retry():
    client = Mock()
    client.put_object.side_effect = ReadTimeoutError(endpoint_url="https://private.example.com")
    with pytest.raises(PhotoStorageError) as error:
        S3Photos(client, "test-photos", "photographs", 300).save(REFERENCE, IMAGE)
    assert not error.value.safe_to_retry


def test_access_denied_after_an_sdk_retry_cannot_reopen_a_capture(client):
    with Stubber(client) as stub:
        stub.add_client_error("put_object", service_error_code="AccessDenied", http_status_code=403,
            response_meta={"RetryAttempts": 1})
        with pytest.raises(PhotoStorageError) as error:
            S3Photos(client, "test-photos", "photographs", 300).save(REFERENCE, IMAGE)
    assert not error.value.safe_to_retry


def test_s3_cleanup_only_deletes_the_specified_object(client):
    with Stubber(client) as stub:
        stub.add_response("delete_object", {}, {"Bucket": "test-photos", "Key": KEY})
        S3Photos(client, "test-photos", "photographs", 300).delete(REFERENCE)
        stub.assert_no_pending_responses()


def test_storage_does_not_weaken_cross_company_reference_validation():
    validate_photo_url(REFERENCE, 12)
    with pytest.raises(OperationError):
        validate_photo_url(REFERENCE, 13)
    with pytest.raises(OperationError):
        validate_photo_url("https://untrusted.example.com/" + KEY, 12)


@pytest.fixture
def s3_configuration(monkeypatch):
    for name, value in {"PHOTO_STORAGE_BACKEND": "s3", "S3_PHOTO_BUCKET": "sistec-test-photos", "S3_REGION": "us-east-1",
            "S3_PHOTO_PREFIX": "photographs", "S3_ENDPOINT_URL": "http://127.0.0.1:5000", "APP_ENV": "test"}.items():
        monkeypatch.setattr(settings, name, value)


@pytest.mark.parametrize("name,value", [("S3_PHOTO_BUCKET", ""), ("S3_REGION", ""), ("S3_PHOTO_PREFIX", "../another-tenant"),
    ("S3_ENDPOINT_URL", ""), ("S3_ENDPOINT_URL", "https://s3.amazonaws.com"), ("S3_ENDPOINT_URL", "http://localhost:5000/private")])
def test_bad_configuration_and_real_aws_are_rejected_in_tests(s3_configuration, monkeypatch, name, value):
    monkeypatch.setattr(settings, name, value)
    with pytest.raises(RuntimeError):
        validate_photo_storage_configuration()


def test_production_cannot_use_the_test_endpoint(s3_configuration, monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    with pytest.raises(RuntimeError, match="fuera de producción"):
        validate_photo_storage_configuration()
