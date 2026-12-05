import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse
from app.core.redis_client import close_redis
from app.core import capture_logging
from app.observability import database
from app.observability.logging import start_logging, stop_logging
from app.observability.middleware import ObservabilityMiddleware
from app.services.upload_sessions import CaptureError
from app.services.errors import OperationError
from app.services.photos import PhotoStorageError
from app.services import dashboard_cache  # Register post-commit invalidation once.
from app.services import live_events  # Publish only after the business transaction commits.
from app.services.live_hub import LiveHub
from app.core.config import settings
from app.api.routes import (
    auth,
    companies,
    users,
    clients,
    equipment,
    services,
    products,
    payments,
    invoices,
    licenses,
    uploads,
    notifications,
    dashboard,
    audit,
)
from app.api.routes import health
from app.api.routes import metrics
from app.api.routes import events
from app.api.routes import photographs

# Garantizar que el directorio estático exista
os.makedirs(os.path.join(settings.STATIC_DIR, "uploads"), exist_ok=True)

@asynccontextmanager
async def lifespan(app):
    app.state.live_hub = LiveHub()
    start_logging()
    try:
        yield
    finally:
        await app.state.live_hub.close()
        close_redis()
        stop_logging()


app = FastAPI(
    lifespan=lifespan,
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json"
)


@app.exception_handler(CaptureError)
async def capture_error(request, exc):
    return JSONResponse(status_code=exc.status, content={"detail": exc.message})


@app.exception_handler(OperationError)
async def operation_error(request, exc):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(PhotoStorageError)
async def photo_storage_error(request, exc):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


# Resolve canonical photo URLs before the generic local static-files mount.
app.include_router(photographs.router, prefix="/static/uploads")
app.mount("/static", StaticFiles(directory=settings.STATIC_DIR), name="static")
app.include_router(health.router, prefix="/health", tags=["Health"])
app.include_router(metrics.router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)
app.add_middleware(ObservabilityMiddleware)


@app.exception_handler(Exception)
async def unexpected_error(request, exc):
    headers = {"X-Request-ID": request.scope.get("request_id", "")}
    origin = request.headers.get("origin")
    if origin in settings.cors_origins_list:
        headers.update({"Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true", "Access-Control-Expose-Headers": "X-Request-ID", "Vary": "Origin"})
    return JSONResponse(status_code=500, content={"detail": "Error interno del servidor"}, headers=headers)

app.include_router(auth.router, prefix=f"{settings.API_V1_STR}/auth", tags=["Auth"])
app.include_router(companies.router, prefix=f"{settings.API_V1_STR}/companies", tags=["Companies (Superadmin)"])
app.include_router(users.router, prefix=f"{settings.API_V1_STR}/users", tags=["Users"])
app.include_router(clients.router, prefix=f"{settings.API_V1_STR}/clients", tags=["Clients"])
app.include_router(equipment.router, prefix=f"{settings.API_V1_STR}/equipment", tags=["Equipment"])
app.include_router(services.router, prefix=f"{settings.API_V1_STR}/services", tags=["Services"])
app.include_router(products.router, prefix=f"{settings.API_V1_STR}/products", tags=["Products"])
app.include_router(payments.router, prefix=f"{settings.API_V1_STR}/payments", tags=["Payments"])
app.include_router(invoices.router, prefix=f"{settings.API_V1_STR}/invoices", tags=["Invoices"])
app.include_router(licenses.router, prefix=f"{settings.API_V1_STR}/licenses", tags=["Licenses"])
app.include_router(uploads.router, prefix=f"{settings.API_V1_STR}/uploads", tags=["Uploads"])
app.include_router(notifications.router, prefix=f"{settings.API_V1_STR}/notifications", tags=["Notifications"])
app.include_router(dashboard.router, prefix=f"{settings.API_V1_STR}/dashboard", tags=["Dashboard"])
app.include_router(audit.router, prefix=f"{settings.API_V1_STR}/audit", tags=["Audit"])
app.include_router(events.router, prefix=f"{settings.API_V1_STR}/events", tags=["Events"])
