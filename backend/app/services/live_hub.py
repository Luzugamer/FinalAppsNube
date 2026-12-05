"""One async Redis subscription per process, bounded queues per browser connection."""
import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.redis_client import validate_test_redis_target
from app.services.errors import OperationError
from app.services.live_access import LiveAccess
from app.services.live_events import channel, merge_notices

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class Subscription:
    access: LiveAccess
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=1))

    def put(self, notice):
        if not self.queue.empty():
            previous = self.queue.get_nowait()
            notice = merge_notices(previous, notice) if previous is not None and notice is not None else None
        self.queue.put_nowait(notice)


class LiveHub:
    def __init__(self):
        self.subscribers = set()
        self.by_company = defaultdict(set)
        self.by_user = Counter()
        self.lock = asyncio.Lock()
        self.task = None
        self.available = False

    async def subscribe(self, access):
        async with self.lock:
            if len(self.subscribers) >= settings.LIVE_MAX_CONNECTIONS or self.by_user[access.user_id] >= settings.LIVE_MAX_PER_USER:
                raise OperationError(429, "Demasiadas conexiones de actualización; cierre otras pestañas")
            if self.task is None:
                await self._start()
            if not self.available:
                raise OperationError(503, "Las actualizaciones están reconectándose")
            subscription = Subscription(access)
            self.subscribers.add(subscription)
            self.by_company[access.company_id].add(subscription)
            self.by_user[access.user_id] += 1
            return subscription

    def unsubscribe(self, subscription):
        if subscription not in self.subscribers:
            return
        self.subscribers.remove(subscription)
        self.by_company[subscription.access.company_id].discard(subscription)
        if not self.by_company[subscription.access.company_id]:
            self.by_company.pop(subscription.access.company_id, None)
        self.by_user[subscription.access.user_id] -= 1
        if not self.by_user[subscription.access.user_id]:
            self.by_user.pop(subscription.access.user_id, None)

    async def _start(self):
        import os
        if settings.APP_ENV == "test":
            validate_test_redis_target(settings.REDIS_URL, os.getenv("TEST_SUITE", ""), settings.REDIS_TEST_ID)
        client = Redis.from_url(settings.REDIS_URL, password=settings.REDIS_PASSWORD.get_secret_value(),
            decode_responses=True, max_connections=2, socket_connect_timeout=settings.REDIS_TIMEOUT_SECONDS,
            socket_timeout=settings.REDIS_TIMEOUT_SECONDS, retry_on_timeout=False)
        pubsub = client.pubsub()
        try:
            if settings.APP_ENV == "test" and await client.get("sistec:test:identity") != settings.REDIS_TEST_ID:
                raise RuntimeError("Redis no confirmó la identidad de pruebas")
            await pubsub.subscribe(channel())
            acknowledgement = await pubsub.get_message(ignore_subscribe_messages=False, timeout=1)
            if not acknowledgement or acknowledgement["type"] != "subscribe":
                raise OperationError(503, "No se pudo iniciar la actualización en vivo")
        except (RedisError, OperationError):
            await pubsub.aclose()
            await client.aclose()
            raise OperationError(503, "Las actualizaciones están temporalmente desconectadas") from None
        self.available = True
        self.task = asyncio.create_task(self._listen(client, pubsub))

    async def _listen(self, client, pubsub):
        try:
            while True:
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1)
                if message is not None:
                    try:
                        self.dispatch(json.loads(message["data"]))
                    except (ValueError, TypeError, KeyError):
                        logger.warning("live_invalid_notice", extra={"event": "live_invalid_notice"})
        except RedisError:
            logger.warning("live_subscription_unavailable", extra={"event": "live_subscription_unavailable"})
        finally:
            self.available = False
            for subscription in tuple(self.subscribers):
                subscription.put(None)
            await pubsub.aclose()
            await client.aclose()
            self.task = None

    def dispatch(self, payload):
        for change in payload["changes"]:
            company = change["company_id"]
            if type(company) is not int or company <= 0:
                continue
            for subscription in self.by_company.get(company, set()) | self.by_company.get(None, set()):
                allowed = subscription.access.topics & set(change["topics"])
                if allowed:
                    subscription.put({"topics": sorted(allowed), "company_ids": [company],
                        "service_ids": change.get("service_ids", []) if allowed & {"services", "payments"} else [],
                        "resync": bool(change.get("resync"))})

    async def close(self):
        if self.task is not None:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
