"""
Evidence Retriever — queries → search → rank → relevant passages.
"""
import asyncio
from typing import Any, Dict, List

import structlog

from agent.retrieval.tavily_client import tavily_client
from agent.retrieval.wikipedia_client import wikipedia_client
from agent.tools.evidence import best_passages, strip_injections
from agent.tools.query_generator import QueryGenerator
from agent.tools.source_ranker import SourceRanker
from app.core.caller_keys import search_key
from app.core.config import settings
from app.core.cost import record_search

logger = structlog.get_logger()

query_generator = QueryGenerator()
source_ranker = SourceRanker()


async def _wikipedia(queries: List[str]) -> List[Dict[str, Any]]:
    record_search(0)  # free
    # The first query is the most specific, the last is the neutral one.
    picked = list(dict.fromkeys([queries[0], queries[-1]])) if queries else []
    rounds = await asyncio.gather(
        *[wikipedia_client.search(q) for q in picked], return_exceptions=True
    )
    if rounds and all(isinstance(r, Exception) for r in rounds):
        raise rounds[0]
    found: Dict[str, Dict[str, Any]] = {}
    for results in rounds:
        for item in results if not isinstance(results, Exception) else []:
            found.setdefault(item["url"], item)
    return list(found.values())


async def search_evidence(
    claim_text: str, queries: List[str], max_sources: int, depth: str = "basic"
) -> List[Dict[str, Any]]:
    """Search, rank and trim each source to the passages about this claim."""
    if search_key():
        raw = await tavily_client.multi_search(
            queries=queries, max_results_per_query=max_sources, search_depth=depth
        )
    else:
        raw = await _wikipedia(queries)
    trimmed = [
        {**r, "content": strip_injections(best_passages(claim_text, r.get("content", "")))}
        for r in raw
    ]
    return source_ranker.rank([r for r in trimmed if r["content"].strip()])[:max_sources]


class EvidenceRetriever:
    def __init__(self, mode: str = "standard"):
        self.mode = mode
        self.max_sources = settings.MAX_SOURCES_PER_CLAIM
        self.search_depth = "advanced" if mode in ("deep", "strict") else "basic"

    async def retrieve(self, claim: Dict[str, Any], iteration: int = 0) -> List[Dict[str, Any]]:
        """Ranked sources for a claim; later rounds search harder and differently."""
        if iteration == 0:
            queries = await query_generator.generate(claim)
        else:
            names = [
                n for k in ("people", "organizations", "locations")
                for n in (claim.get("entities") or {}).get(k, [])
            ]
            queries = [claim["text"], *([" ".join(names[:3])] if names else [])]
        sources = await search_evidence(
            claim["text"], queries, self.max_sources,
            depth="advanced" if iteration > 0 else self.search_depth,
        )
        logger.info("evidence_retrieved", claim_id=claim.get("id"), iteration=iteration, count=len(sources))
        return sources
