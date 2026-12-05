"""Local disk and private S3 adapters. Neither adapter decides tenant ownership."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import os
import re
from urllib.parse import urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, ParamValidationError, PartialCredentialsError

from app.core.config import settings
from app.services.errors import OperationError
from app.services.photos import PhotoDelivery, PhotoStorageError, photo_parts

CONTENT_TYPES = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def validate_photo_storage_configuration() -> None:
    if settings.PHOTO_STORAGE_BACKEND == "local":
        return
    bucket = settings.S3_PHOTO_BUCKET
    if (not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket)
            or ".." in bucket or re.fullmatch(r"[0-9.]+", bucket)):
        raise RuntimeError("Configure un nombre válido en S3_PHOTO_BUCKET")
    if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-[0-9]+", settings.S3_REGION):
        raise RuntimeError("Configure la región del bucket en S3_REGION")
    if not re.fullmatch(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", settings.S3_PHOTO_PREFIX):
        raise RuntimeError("S3_PHOTO_PREFIX debe contener segmentos sin rutas relativas")
    if settings.S3_ENDPOINT_URL:
        endpoint = urlsplit(settings.S3_ENDPOINT_URL)
        if (settings.APP_ENV == "production" or endpoint.scheme not in ("http", "https")
                or not endpoint.hostname or endpoint.username or endpoint.password
                or endpoint.path not in ("", "/") or endpoint.query or endpoint.fragment):
            raise RuntimeError("S3_ENDPOINT_URL solo admite emuladores fuera de producción")
        if settings.APP_ENV == "test" and endpoint.hostname not in ("127.0.0.1", "localhost"):
            raise RuntimeError("Las pruebas S3 solo pueden usar su emulador local")
    elif settings.APP_ENV == "test":
        raise RuntimeError("Las pruebas S3 requieren un emulador; AWS real está bloqueado")


@lru_cache(maxsize=8)
def s3_client(region: str, endpoint: str, connect_timeout: float, read_timeout: float):
    config = Config(signature_version="s3v4", connect_timeout=connect_timeout,
        read_timeout=read_timeout, max_pool_connections=32,
        retries={"total_max_attempts": 2, "mode": "standard"},
        ignore_configured_endpoint_urls=True,
        s3={"addressing_style": "path" if endpoint else "auto"})
    # Instance-role credentials in AWS. Emulators receive dummy credentials explicitly.
    credentials = {"aws_access_key_id": "sistec-local-test", "aws_secret_access_key": "sistec-local-test"} if endpoint else {}
    return boto3.session.Session().client("s3", region_name=region,
        endpoint_url=endpoint or None, config=config, **credentials)


@dataclass(frozen=True)
class LocalPhotos:
    root: Path

    def path(self, reference: str) -> Path:
        company, filename = photo_parts(reference)
        path = self.root / str(company) / filename
        if not path.resolve().is_relative_to(self.root.resolve()):
            raise OperationError(404, "Fotografía no encontrada")
        return path

    def save(self, reference: str, contents: bytes) -> None:
        target = self.path(reference)
        temporary = target.with_name("." + target.name + ".tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open("xb") as output:
                output.write(contents)
            os.replace(temporary, target)
        except OSError:
            raise PhotoStorageError(safe_to_retry=True, status_code=507) from None
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                raise PhotoStorageError(safe_to_retry=True, status_code=507) from None

    def delete(self, reference: str) -> None:
        try:
            self.path(reference).unlink(missing_ok=True)
        except OSError:
            raise PhotoStorageError() from None

    def delivery(self, reference: str, method: str) -> PhotoDelivery:
        path = self.path(reference)
        if not path.is_file():
            raise OperationError(404, "Fotografía no encontrada")
        return PhotoDelivery(str(path))


@dataclass(frozen=True)
class S3Photos:
    client: object
    bucket: str
    prefix: str
    expires: int

    def key(self, reference: str) -> str:
        company, filename = photo_parts(reference)
        return f"{self.prefix}/{company}/{filename}"

    def save(self, reference: str, contents: bytes) -> None:
        try:
            self.client.put_object(Bucket=self.bucket, Key=self.key(reference), Body=contents,
                ContentType=CONTENT_TYPES[Path(reference).suffix], IfNoneMatch="*",
                ServerSideEncryption="AES256", CacheControl="private, max-age=300")
        except ClientError as error:
            # A timeout, server error or retry ending in 412 may follow a successful
            # write. Do not reopen the single-use QR capability in that case.
            code = error.response.get("Error", {}).get("Code", "")
            metadata = error.response.get("ResponseMetadata", {})
            status = metadata.get("HTTPStatusCode")
            definite = (metadata.get("RetryAttempts", 0) == 0 and status in (400, 401, 403, 404)
                and code not in ("RequestTimeout", "RequestTimeoutException"))
            raise PhotoStorageError(safe_to_retry=definite) from None
        except (NoCredentialsError, PartialCredentialsError, ParamValidationError):
            raise PhotoStorageError(safe_to_retry=True) from None
        except BotoCoreError:
            raise PhotoStorageError() from None

    def delete(self, reference: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=self.key(reference))
        except (ClientError, BotoCoreError):
            raise PhotoStorageError() from None

    def delivery(self, reference: str, method: str) -> PhotoDelivery:
        try:
            operation = "head_object" if method == "HEAD" else "get_object"
            url = self.client.generate_presigned_url(operation,
                Params={"Bucket": self.bucket, "Key": self.key(reference)}, ExpiresIn=self.expires)
            return PhotoDelivery(url, redirect=True)
        except (ClientError, BotoCoreError):
            raise PhotoStorageError() from None


def photo_storage() -> LocalPhotos | S3Photos:
    validate_photo_storage_configuration()
    if settings.PHOTO_STORAGE_BACKEND == "local":
        return LocalPhotos(Path(settings.STATIC_DIR) / "uploads")
    try:
        client = s3_client(settings.S3_REGION, settings.S3_ENDPOINT_URL,
            settings.S3_CONNECT_TIMEOUT_SECONDS, settings.S3_READ_TIMEOUT_SECONDS)
    except (ClientError, BotoCoreError):
        raise PhotoStorageError(safe_to_retry=True) from None
    return S3Photos(client, settings.S3_PHOTO_BUCKET, settings.S3_PHOTO_PREFIX, settings.S3_SIGNED_URL_SECONDS)
