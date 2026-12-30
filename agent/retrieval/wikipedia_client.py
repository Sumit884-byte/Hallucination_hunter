"""
Key-free evidence from Wikipedia. Used when no Tavily key is available, so a
fresh install can still find real sources.

The search API allows few calls per minute, so it is used only to find titles.
Articles are read as ordinary pages, which are served from cache.
"""
import asyncio
import random
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote
from weakref import WeakKeyDictionary

import httpx
import structlog

from app.core.config import settings
from app.services.page_fetcher import html_to_text

logger = structlog.get_logger()

SITE = "https://en.wikipedia.org"
MAX_PARALLEL = 2
ATTEMPTS = 4
CACHE_SECONDS = 3600
CACHE_ITEMS = 200
_BODY = re.compile(r'<div[^>]*id="mw-content-text".*?(?=<div[^>]*class="printfooter"|<div[^>]*id="catlinks"|\Z)', re.S)


class WikipediaBusy(RuntimeError):
    """Wikipedia refused or could not run the search. Not the same as no results."""


class WikipediaClient:
    def __init__(self) -> None:
        self._cache: Dict[Tuple, Tuple[float, Any]] = {}
        self._gates: "WeakKeyDictionary[Any, asyncio.Semaphore]" = WeakKeyDictionary()
        self._resume_at = 0.0  # set when Wikipedia asks us to pause

    def _gate(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if loop not in self._gates:
            self._gates[loop] = asyncio.Semaphore(MAX_PARALLEL)
        return self._gates[loop]

    def _cached(self, key: Tuple) -> Optional[Any]:
        hit = self._cache.get(key)
        return hit[1] if hit and time.monotonic() - hit[0] < CACHE_SECONDS else None

    def _remember(self, key: Tuple, value: Any) -> None:
        while len(self._cache) >= CACHE_ITEMS:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (time.monotonic(), value)

    async def search(self, query: str, max_results: int = 3) -> List[Dict[str, Any]]:
        async with httpx.AsyncClient(
            timeout=settings.SEARCH_TIMEOUT_SECONDS,
            headers={"User-Agent": settings.WIKIPEDIA_USER_AGENT},
            follow_redirects=True,
        ) as client:
            titles = await self._titles(client, query[:280], max_results)
            pages = await asyncio.gather(
                *[self._page(client, t) for t in titles], return_exceptions=True
            )
        good = [(rank, p) for rank, p in enumerate(pages) if isinstance(p, dict) and p]
        if titles and not good:
            raise WikipediaBusy("Wikipedia articles could not be read.")
        return [{**page, "score": round(0.8 - 0.1 * rank, 2)} for rank, page in good]

    async def _titles(self, client: httpx.AsyncClient, query: str, limit: int) -> List[str]:
        """Matching article titles; waits as long as Wikipedia asks, within our limit."""
        key = ("search", query.lower(), limit)
        cached = self._cached(key)
        if cached is not None:
            return cached
        deadline = time.monotonic() + settings.WIKIPEDIA_MAX_WAIT_SECONDS
        async with self._gate():
            for attempt in range(ATTEMPTS):
                if self._resume_at > deadline:
                    break
                await asyncio.sleep(max(0.0, self._resume_at - time.monotonic()))
                r = await client.get(f"{SITE}/w/api.php", params={
                    "action": "query", "format": "json", "formatversion": "2",
                    "list": "search", "srsearch": query, "srlimit": limit, "srprop": "",
                })
                if r.status_code == 200:
                    data = r.json()
                    # A busy search still answers 200, with an "error" object.
                    if "error" not in data:
                        titles = [x["title"] for x in data.get("query", {}).get("search", [])]
                        self._remember(key, titles)
                        return titles
                elif r.status_code != 429 and r.status_code < 500:
                    r.raise_for_status()
                asked = r.headers.get("retry-after", "")
                pause = int(asked) if asked.isdigit() else 0.7 * 2 ** attempt
                self._resume_at = max(self._resume_at, time.monotonic() + pause + random.random() * 0.3)
        raise WikipediaBusy("Wikipedia search is busy.")

    async def _page(self, client: httpx.AsyncClient, title: str) -> Dict[str, Any]:
        key = ("page", title)
        page = self._cached(key)
        if page is None:
            url = f"{SITE}/wiki/{quote(title.replace(' ', '_'), safe='()_,:')}"
            r = await client.get(url)
            r.raise_for_status()
            body = _BODY.search(r.text)
            _, text = await asyncio.to_thread(html_to_text, body.group(0) if body else r.text)
            page = {"url": url, "title": title, "content": text, "published_date": None} if text else {}
            self._remember(key, page)
        return page


wikipedia_client = WikipediaClient()
