"""
Shared Redis client singleton (Phase 2: cache + metrics + cost counters).

One lazy client for the whole backend; `set_redis` overrides it in tests.
Connection errors are handled by callers (fail-open), never here.
"""
import time
from typing import Any, Dict, Optional, Tuple
import structlog
from app.core.config import settings

logger = structlog.get_logger()

_client = None


class MemoryStore:
    """The few Redis commands this app uses, for a single process."""

    MAX_KEYS = 5000

    def __init__(self):
        self._data: Dict[str, Tuple[Any, Optional[float]]] = {}

    def _read(self, key):
        value, expires = self._data.get(key, (None, None))
        if expires is not None and expires <= time.time():
            self._data.pop(key, None)
            return None, None
        return value, expires

    def _write(self, key, value, expires):
        if key not in self._data and len(self._data) >= self.MAX_KEYS:
            now = time.time()
            for k in [k for k, (_, e) in self._data.items() if e is not None and e <= now]:
                del self._data[k]
            while len(self._data) >= self.MAX_KEYS:
                self._data.pop(next(iter(self._data)))
        self._data[key] = (value, expires)

    async def get(self, key):
        return self._read(key)[0]

    async def setex(self, key, ttl, value):
        self._write(key, value, time.time() + ttl)

    async def incrby(self, key, amount=1):
        value, expires = self._read(key)
        self._write(key, (value or 0) + amount, expires)
        return self._data[key][0]

    async def incr(self, key):
        return await self.incrby(key, 1)

    incrbyfloat = incrby

    async def expire(self, key, ttl):
        value, _ = self._read(key)
        if value is not None:
            self._write(key, value, time.time() + ttl)

    async def ttl(self, key):
        value, expires = self._read(key)
        if value is None:
            return -2
        return -1 if expires is None else max(0, int(expires - time.time()))


def get_redis():
    """Lazy Redis client singleton."""
    global _client
    if _client is None and not settings.REDIS_URL:
        _client = MemoryStore()
    if _client is None:
        import redis.asyncio as aioredis
        _client = aioredis.from_url(
            settings.REDIS_URL,
            socket_timeout=settings.REDIS_SOCKET_TIMEOUT,
            socket_connect_timeout=settings.REDIS_SOCKET_TIMEOUT,
            health_check_interval=30,
            decode_responses=True,
        )
    return _client


def set_redis(client) -> None:
    """Override the client (tests). Pass None to reset to lazy init."""
    global _client
    _client = client


async def incr_counter(name: str, amount: int = 1) -> None:
    """Best-effort counter increment; silent when Redis is down."""
    try:
        await get_redis().incrby(name, amount)
    except Exception as e:
        logger.warning("counter_unavailable", counter=name, error=str(e))


async def incr_float_counter(name: str, amount: float) -> None:
    """Best-effort float counter increment; silent when Redis is down."""
    try:
        await get_redis().incrbyfloat(name, amount)
    except Exception as e:
        logger.warning("counter_unavailable", counter=name, error=str(e))


async def read_counter(name: str) -> int:
    """Read an int counter; 0 when Redis is down or key missing."""
    try:
        value = await get_redis().get(name)
        return int(value) if value is not None else 0
    except Exception:
        return 0


async def read_float_counter(name: str) -> float:
    """Read a float counter; 0.0 when Redis is down or key missing."""
    try:
        value = await get_redis().get(name)
        return float(value) if value is not None else 0.0
    except Exception:
        return 0.0


def counter_names() -> dict:
    """Central counter key registry (prefixes keep Redis tidy)."""
    return {
        "checks": "tl:metrics:checks",
        "cache_hits": "tl:metrics:cache_hits",
        "cache_misses": "tl:metrics:cache_misses",
        "tokens_in": "tl:metrics:tokens_in",
        "tokens_out": "tl:metrics:tokens_out",
        "searches": "tl:metrics:searches",
        "cost_usd": "tl:metrics:cost_usd",
    }
