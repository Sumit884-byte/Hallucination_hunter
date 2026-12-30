"""Check quotations against the page or text they are attributed to."""
import asyncio
import re
from typing import Any, Dict, List, Optional

from agent.tools.quotes import check_quote
from app.services.page_fetcher import FetchError, fetch_text

UNREACHABLE = "SOURCE_UNREACHABLE"
MIN_READABLE = 200
_QUOTE = r"[\"“”]([^\"“”]{12,1200})[\"“”]"
_LINK = r"(?:\[[^\]]*\]\((https?://[^\s)]+)\)|(https?://[^\s)\]>\"”]+))"
_PAIR = re.compile(_QUOTE + r"([^\"“”]{0,300}?)" + _LINK, re.S)


def find_quotes(text: str, limit: int = 8) -> List[Dict[str, str]]:
    """Quotations in a passage that are followed by a link."""
    pairs = []
    for m in _PAIR.finditer(text or ""):
        pairs.append({"quote": m.group(1).strip(), "url": (m.group(3) or m.group(4)).rstrip(".,;")})
    return pairs[:limit]


async def check_one(quote: str, url: Optional[str] = None, source_text: Optional[str] = None) -> Dict[str, Any]:
    title, final_url, text = "", url or "", source_text or ""
    if not text.strip():
        problem = ""
        try:
            final_url, title, text = await fetch_text(url or "")
            if len(text) < MIN_READABLE:
                problem = "That page has almost no readable text. It may need a browser. Paste the source text instead."
        except FetchError as e:
            problem = str(e)
        if problem:
            return {
                "quote": quote, "status": UNREACHABLE, "reason": problem, "url": final_url, "title": title,
                "similarity": None, "passage": "", "before": "", "after": "", "changes": [], "omissions": False,
            }
    result = await asyncio.to_thread(check_quote, quote, text)
    return {"quote": quote, "url": final_url, "title": title, **result}


async def check_many(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    gate = asyncio.Semaphore(4)

    async def run(item):
        async with gate:
            return await check_one(item["quote"], item.get("url"), item.get("source_text"))

    return list(await asyncio.gather(*[run(i) for i in items]))
