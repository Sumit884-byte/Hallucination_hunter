"""
Keys a caller supplies for one request only.

They live in a ContextVar for the length of the request. They are never
logged, cached or stored.
"""
from contextvars import ContextVar

from app.core.config import settings

_llm: ContextVar[str] = ContextVar("tl_llm_key", default="")
_search: ContextVar[str] = ContextVar("tl_search_key", default="")

PLACEHOLDERS = {"", "your_gemini_api_key_here", "your_openai_api_key_here", "your_tavily_api_key_here"}


class CallerKeysMiddleware:
    """Pure ASGI middleware, so the values reach streaming responses too."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and settings.ALLOW_CALLER_KEYS:
            headers = {k: v for k, v in scope.get("headers", [])}
            _llm.set(headers.get(b"x-llm-key", b"").decode("latin-1").strip()[:300])
            _search.set(headers.get(b"x-search-key", b"").decode("latin-1").strip()[:300])
        await self.app(scope, receive, send)


def _real(key: str) -> str:
    return "" if key in PLACEHOLDERS else key


def caller_llm_key() -> str:
    return _llm.get()


def llm_key() -> str:
    server = settings.GEMINI_API_KEY if settings.LLM_PROVIDER == "gemini" else settings.OPENAI_API_KEY
    return _llm.get() or _real(server)


def search_key() -> str:
    return _search.get() or _real(settings.TAVILY_API_KEY)
