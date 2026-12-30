"""
Key-free evidence from Wikipedia. Used when no Tavily key is available, so a
fresh install can still find real sources.
"""
import asyncio
import random
import time
from typing import Any, Dict, List, Tuple
from weakref import WeakKeyDictionary

import httpx
import structlog

from app.core.config import settings

logger = structlog.get_logger()

API_URL = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "TruthLayer/2.0 (claim verification)"


MAX_PARALLEL = 2
ATTEMPTS = 4
CACHE_SECONDS = 3600
CACHE_ITEMS = 200


class WikipediaBusy(RuntimeError):
    """Wikipedia refused or could not run the search. Not the same as no results."""


class WikipediaClient:
    def __init__(self) -> None:
        self._cache: Dict[Tuple, Tuple[float, Any]] = {}
        self._gates: "WeakKeyDictionary[Any, asyncio.Semaphore]" = WeakKeyDictionary()

    def _gate(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if loop not in self._gates:
            self._gates[loop] = asyncio.Semaphore(MAX_PARALLEL)
        return self._gates[loop]

    async def _query(self, client: httpx.AsyncClient, **params: Any) -> Dict[str, Any]:
        """One API call: cached, limited in parallel, and retried politely."""
        key = tuple(sorted(params.items()))
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        async with self._gate():
            for attempt in range(ATTEMPTS):
                wait = 0.7 * 2 ** attempt
                r = await client.get(API_URL, params={
                    "action": "query", "format": "json", "formatversion": "2", **params,
                })
                if r.status_code == 200:
                    data = r.json()
                    # A busy search still answers 200, with an "error" object.
                    if "error" not in data:
                        while len(self._cache) >= CACHE_ITEMS:
                            self._cache.pop(next(iter(self._cache)))
                        self._cache[key] = (time.monotonic(), data)
                        return data
                elif r.status_code != 429 and r.status_code < 500:
                    r.raise_for_status()
                elif r.headers.get("retry-after", "").isdigit():
                    wait = max(wait, int(r.headers["retry-after"]))
                if attempt == ATTEMPTS - 1 or wait > 10:
                    break
                await asyncio.sleep(wait + random.random() * 0.3)
        raise WikipediaBusy("Wikipedia search is busy.")

    async def search(self, query: str, max_results: int = 3) -> List[Dict[str, Any]]:
        async with httpx.AsyncClient(
            timeout=settings.SEARCH_TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT}
        ) as client:
            found = await self._query(
                client, list="search", srsearch=query[:280], srlimit=max_results, srprop=""
            )
            titles = [r["title"] for r in found.get("query", {}).get("search", [])]
            pages = await asyncio.gather(
                *[self._page(client, t) for t in titles], return_exceptions=True
            )
        good = [(rank, p) for rank, p in enumerate(pages) if p and not isinstance(p, BaseException)]
        if titles and not good:
            raise WikipediaBusy("Wikipedia articles could not be read.")
        return [{**page, "score": round(0.8 - 0.1 * rank, 2)} for rank, page in good]

    async def _page(self, client: httpx.AsyncClient, title: str) -> Dict[str, Any]:
        """Full plain text of one article (the API serves one full extract at a time)."""
        data = await self._query(
            client, titles=title, prop="extracts|info", explaintext=1,
            exsectionformat="plain", inprop="url", redirects=1,
        )
        pages = data.get("query", {}).get("pages", [])
        if not pages or not pages[0].get("extract"):
            return {}
        return {
            "url": pages[0].get("fullurl", ""),
            "title": pages[0].get("title", title),
            "content": pages[0]["extract"],
            "published_date": None,
        }


wikipedia_client = WikipediaClient()
