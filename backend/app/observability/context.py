from contextvars import ContextVar

request_id = ContextVar("request_id", default=None)
actor = ContextVar("telemetry_actor", default=None)


def bind_actor(user_id: int, company_id: int | None):
    # FastAPI copies context into sync dependency threads. Mutating this per-request
    # object preserves the validated identity for the outer ASGI logger.
    context = actor.get()
    if context is not None:
        context.update(usuario_id=user_id, empresa_id=company_id)
