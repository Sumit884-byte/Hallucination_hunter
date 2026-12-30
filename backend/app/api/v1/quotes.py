"""Routes that need no AI key: exact-quote checks and evidence search."""
import asyncio
from typing import Any, Dict, List, Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from agent.tools.evidence import mark_copies, split_sentences
from agent.tools.evidence_retriever import search_evidence
from app.core.security import require_api_key
from app.services.quote_service import check_many, find_quotes

router = APIRouter()
logger = structlog.get_logger()


class QuoteItem(BaseModel):
    quote: str = Field(..., min_length=8, max_length=4000)
    url: Optional[str] = Field(default=None, max_length=2000)
    source_text: Optional[str] = Field(default=None, max_length=400_000)

    @model_validator(mode="after")
    def _needs_source(self):
        if not (self.url or "").strip() and not (self.source_text or "").strip():
            raise ValueError("Give a source link or paste the source text.")
        return self


class QuoteCheckRequest(BaseModel):
    items: List[QuoteItem] = Field(default_factory=list, max_length=8)
    text: Optional[str] = Field(default=None, max_length=50_000)


class EvidenceRequest(BaseModel):
    text: str = Field(..., min_length=10, max_length=5000)


@router.post("/quotes/check")
async def check_quotes(request: QuoteCheckRequest, _key=Depends(require_api_key)) -> Dict[str, Any]:
    """Does the source really contain these words? Checked by code, not by AI."""
    items = [i.model_dump() for i in request.items]
    if not items and request.text:
        items = find_quotes(request.text)
    if not items:
        raise HTTPException(422, "No quotation followed by a link was found.")
    results = await check_many(items)
    counts: Dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"results": results, "counts": counts}


@router.post("/evidence")
async def find_evidence(request: EvidenceRequest, _key=Depends(require_api_key)) -> Dict[str, Any]:
    """Relevant passages for each sentence. Gives no verdict."""
    sentences = [s for s in split_sentences(request.text) if len(s) >= 15][:6] or [request.text]
    gate = asyncio.Semaphore(3)

    async def one(sentence: str) -> Dict[str, Any]:
        async with gate:
            try:
                sources = mark_copies(await search_evidence(sentence, [sentence], 3))
                failed = False
            except Exception as e:
                logger.warning("evidence_search_failed", error=type(e).__name__)
                sources, failed = [], True
        return {"text": sentence, "search_failed": failed, "sources": [
            {"url": s["url"], "title": s.get("title"), "passage": s["content"][:900],
             "source_type": s.get("source_type"), "copy_of": s.get("copy_of")}
            for s in sources
        ]}

    return {"judged": False, "sentences": list(await asyncio.gather(*[one(s) for s in sentences]))}
