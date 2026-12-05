import os
from typing import List, Literal
from pydantic_settings import BaseSettings
from pydantic import AnyHttpUrl, validator, Field, SecretStr

class Settings(BaseSettings):
    APP_ENV: Literal["development", "test", "production"] = "production"
    MFA_ENCRYPTION_KEY: SecretStr = SecretStr("")
    MFA_CHALLENGE_SECONDS: int = Field(default=300, ge=30, le=600)
    MFA_RECENT_SECONDS: int = Field(default=300, ge=30, le=600)
    METRICS_TOKEN: SecretStr = SecretStr("")
    LOG_INGEST_URL: str = ""
    LOG_INGEST_TOKEN: SecretStr = SecretStr("")
    LOG_QUEUE_SIZE: int = Field(default=1024, ge=1, le=10000)
    LOG_INGEST_TIMEOUT_SECONDS: float = Field(default=0.5, gt=0, le=3)
    STATIC_DIR: str = "static"
    PHOTO_STORAGE_BACKEND: Literal["local", "s3"] = "local"
    S3_PHOTO_BUCKET: str = ""
    S3_REGION: str = ""
    S3_PHOTO_PREFIX: str = "photographs"
    S3_ENDPOINT_URL: str = ""
    S3_SIGNED_URL_SECONDS: int = Field(default=300, ge=60, le=900)
    S3_CONNECT_TIMEOUT_SECONDS: float = Field(default=2, gt=0, le=10)
    S3_READ_TIMEOUT_SECONDS: float = Field(default=5, gt=0, le=30)
    REDIS_URL: str = "redis://redis:6379/0"
    REDIS_PASSWORD: SecretStr = SecretStr("")
    REDIS_NAMESPACE: str = Field(default="main", pattern=r"^[A-Za-z0-9_-]{1,80}$")
    REDIS_TIMEOUT_SECONDS: float = Field(default=0.4, gt=0, le=5)
    REDIS_MAX_CONNECTIONS: int = Field(default=50, ge=1, le=200)
    REDIS_TEST_ID: str = ""
    QR_SESSION_SECONDS: int = Field(default=600, ge=1, le=3600)
    QR_EXPIRED_RETENTION_SECONDS: int = Field(default=60, ge=1, le=600)
    DASHBOARD_CACHE_SECONDS: int = Field(default=15, ge=1, le=60)
    LIVE_HEARTBEAT_SECONDS: float = Field(default=15, ge=0.1, le=60)
    LIVE_COALESCE_SECONDS: float = Field(default=0.1, ge=0, le=1)
    LIVE_MAX_CONNECTIONS: int = Field(default=512, ge=1, le=10000)
    LIVE_MAX_PER_USER: int = Field(default=4, ge=1, le=20)
    PROJECT_NAME: str = "SisTec API"
    API_V1_STR: str = "/api"
    SECRET_KEY: str = "super_secret_jwt_key_sistec_2026"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480
    DATABASE_URL: str = "postgresql://sistec_user:sistec_password@postgres:5432/sistec_db"
    DB_STARTUP_MODE: Literal["initialize", "verify"] = "initialize"
    DB_POOL_SIZE: int = Field(default=20, ge=1, le=100)
    DB_MAX_OVERFLOW: int = Field(default=40, ge=0, le=100)
    DB_CONNECT_TIMEOUT_SECONDS: int = Field(default=5, ge=2, le=30)
    DB_SSL_MODE: Literal["", "disable", "allow", "prefer", "require", "verify-ca", "verify-full"] = ""
    DB_SSL_ROOT_CERT_FILE: str = ""
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174,http://localhost:5175,http://127.0.0.1:5175"

    @property
    def cors_origins_list(self) -> List[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    class Config:
        case_sensitive = True
        env_file = ".env"

# Local/test containers pass an empty value to avoid inheriting a workstation's
# .env. Existing deployments keep the previous configuration-file behavior.
settings = Settings(_env_file=os.getenv("SISTEC_ENV_FILE", ".env") or None)
