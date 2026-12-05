"""Actual S3 HTTP protocol against Moto, real Redis/PG and independent backends.

All buckets and credentials are disposable. No AWS account is accessed.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import boto3
from botocore.config import Config
import httpx
from moto.server import ThreadedMotoServer
import pytest

from app.core.config import settings
from app.services.photos import PhotoStorageError
from app.services.upload_sessions import CaptureError, upload_sessions
from testing.baseline import evidence, json_response
from testing.installation import live_api

pytestmark = [pytest.mark.integration, pytest.mark.storage]
IMAGE_BYTES = b"\xff\xd8\xffsistec-s3-integration"
IMAGE = {"file": ("camera.jpg", IMAGE_BYTES, "image/jpeg")}


@pytest.fixture(scope="module")
def s3_server():
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    try:
        yield f"http://{host}:{port}"
    finally:
        server.stop()


@pytest.fixture
def s3_store(s3_server, monkeypatch):
    bucket = "sistec-test-" + uuid4().hex
    client = boto3.client("s3", endpoint_url=s3_server, region_name="us-east-1",
        aws_access_key_id="sistec-local-test", aws_secret_access_key="sistec-local-test",
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}))
    client.create_bucket(Bucket=bucket)
    values = {"PHOTO_STORAGE_BACKEND": "s3", "S3_PHOTO_BUCKET": bucket, "S3_REGION": "us-east-1",
        "S3_ENDPOINT_URL": s3_server, "S3_PHOTO_PREFIX": "photographs", "S3_SIGNED_URL_SECONDS": "300"}
    for key, value in values.items():
        monkeypatch.setattr(settings, key, int(value) if key == "S3_SIGNED_URL_SECONDS" else value)
    try:
        yield client, bucket, values
    finally:
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
            objects = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            if objects:
                client.delete_objects(Bucket=bucket, Delete={"Objects": objects})
        client.delete_bucket(Bucket=bucket)
        client.close()


def keys(store):
    client, bucket, _ = store
    return [obj["Key"] for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket)
            for obj in page.get("Contents", [])]


def create_capture(case, http=None):
    return json_response((http or case.client).post("/api/uploads/session/create", headers=case.actor("A").headers))["session_id"]


def test_s3_upload_download_and_company_references(business_case, s3_store):
    case = business_case
    company = case.environment.tenants["A"].id
    response = case.client.post("/api/uploads/file", headers=case.actor("A").headers, files=IMAGE)
    url = json_response(response)["url"]
    assert url.startswith(f"/static/uploads/{company}/")
    assert keys(s3_store) == [f"photographs/{company}/" + url.rsplit("/", 1)[1]]
    assert case.client.get(url, follow_redirects=False).status_code == 307
    with httpx.Client(trust_env=False) as browser:
        location = case.client.get(url, follow_redirects=False).headers["location"]
        assert browser.get(location).content == IMAGE_BYTES
        head = case.client.head(url, follow_redirects=False)
        assert browser.head(head.headers["location"]).status_code == 200
    for label, status in (("A", 201), ("B", 400)):
        result = case.client.post("/api/equipment/", headers=case.actor(label).headers, json={
            "cliente_id": case.records[label]["customer"]["id"], "tipo": "Laptop", "marca": "S3", "modelo": "Test", "imagen_url": url})
        assert result.status_code == status
        order = case.records[label]["orders"]["payment"]["id"]
        result = case.client.patch(f"/api/services/{order}/status", headers=case.actor(label).headers,
            json={"estado": "EN_PROCESO", "imagen_url": url})
        assert result.status_code == (200 if label == "A" else 400)
        persisted = case.client.get(f"/api/services/{order}", headers=case.actor(label).headers).json()
        assert persisted["imagen_url"] == (url if label == "A" else None)
        if label == "B":
            assert persisted["estado"] == case.records[label]["orders"]["payment"]["estado"]


def test_unauthorized_or_invalid_uploads_do_not_create_objects(business_case, s3_store):
    case = business_case
    assert case.client.post("/api/uploads/file", files=IMAGE).status_code == 401
    assert case.client.post(f"/api/uploads/file?empresa_id={case.environment.tenants['B'].id}",
        headers=case.actor("A").headers, files=IMAGE).status_code == 403
    assert case.client.post("/api/uploads/file", headers=case.actor("A").headers,
        files={"file": ("fake.jpg", b"not-an-image", "image/jpeg")}).status_code == 400
    assert case.client.post("/api/uploads/file", headers=case.actor("A").headers,
        files={"file": ("large.jpg", b"\xff\xd8\xff" + b"x" * (10 * 1024 * 1024), "image/jpeg")}).status_code == 413
    assert keys(s3_store) == []


def test_s3_qr_is_shared_by_processes_and_survives_backend_restart(business_case, s3_store):
    case = business_case
    before = set(Path(settings.STATIC_DIR).rglob("*.jpg"))
    with live_api("s3-first", suite="integration", overrides=s3_store[2]) as first, \
            live_api("s3-second", suite="integration", overrides=s3_store[2]) as second:
        assert first.test_process_pid != second.test_process_pid
        token = create_capture(case, first)
        path = f"/api/uploads/session/{token}"
        gate = Barrier(3)
        def upload(http):
            gate.wait(timeout=10)
            return http.post(path + "/upload", files=IMAGE)
        with ThreadPoolExecutor(2) as pool:
            pending = [pool.submit(upload, http) for http in (first, second)]
            gate.wait(timeout=10)
            responses = [future.result(timeout=15) for future in pending]
        assert sorted(response.status_code for response in responses) == [200, 409]
        completed = json_response(second.get(path, headers=case.actor("A").headers))
        assert completed["status"] == "COMPLETED" and len(keys(s3_store)) == 1
        url = completed["photo_url"]
        assert second.get(path, headers=case.actor("B").headers).status_code == 404
        assert first.post(path + "/upload", files=IMAGE).status_code == 409
        assert before == set(Path(settings.STATIC_DIR).rglob("*.jpg"))
    with live_api("s3-restarted", suite="integration", overrides=s3_store[2]) as restarted:
        assert restarted.get(path, headers=case.actor("A").headers).json()["photo_url"] == url
        photo = restarted.get(url, follow_redirects=True)
        assert photo.status_code == 200 and photo.content == IMAGE_BYTES
    evidence("s3-two-process-qr", {"store": "local S3 emulator", "upload_statuses": [200, 409],
        "one_object": True, "public_read": True, "no_local_photo": True, "backend_restart": True})


@pytest.mark.parametrize("safe", [True, False])
def test_storage_failures_only_reopen_definitively_failed_captures(business_case, s3_store, monkeypatch, safe):
    case = business_case
    token = create_capture(case)
    def failure(*args):
        raise PhotoStorageError(safe_to_retry=safe)
    with monkeypatch.context() as patch:
        patch.setattr("app.api.routes.uploads._write_image", failure)
        response = case.client.post(f"/api/uploads/session/{token}/upload", files=IMAGE)
        assert response.status_code == 503
    assert upload_sessions.transition(token)["status"] == ("PENDING" if safe else "UPLOADING")
    result = case.client.post(f"/api/uploads/session/{token}/upload", files=IMAGE)
    assert result.status_code == (200 if safe else 409)


def test_lost_write_acknowledgement_does_not_allow_a_second_s3_write(business_case, s3_store, monkeypatch):
    from app.api.routes import uploads
    original = uploads._write_image
    def lost_ack(*args):
        original(*args)
        raise PhotoStorageError()
    token = create_capture(business_case)
    path = f"/api/uploads/session/{token}/upload"
    with monkeypatch.context() as patch:
        patch.setattr(uploads, "_write_image", lost_ack)
        assert business_case.client.post(path, files=IMAGE).status_code == 503
    assert len(keys(s3_store)) == 1
    assert business_case.client.post(path, files=IMAGE).status_code == 409
    assert len(keys(s3_store)) == 1


def test_confirmed_capture_expiration_cleans_up_the_s3_object(business_case, s3_store, monkeypatch):
    token = create_capture(business_case)
    original = upload_sessions.transition
    def expired(token, action="read", claim="", url=""):
        if action == "complete":
            raise CaptureError(410, "Captura expirada")
        return original(token, action, claim, url)
    monkeypatch.setattr(upload_sessions, "transition", expired)
    assert business_case.client.post(f"/api/uploads/session/{token}/upload", files=IMAGE).status_code == 410
    assert keys(s3_store) == []
