"""
Claim Verifier — verifies claims using ONLY retrieved evidence.
Never uses LLM's internal knowledge as evidence.
"""
import re
from typing import Any, Dict, List
import structlog
from agent.tools.llm_client import llm_client
from agent.tools.evidence import independent_count, mark_copies
from agent.tools.quotes import EXACT, check_quote
from agent.prompts.prompts import CLAIM_VERIFICATION_SYSTEM, CLAIM_VERIFICATION_USER

logger = structlog.get_logger()

# Map LLM internal verdict to external verdict
VERDICT_MAP = {
    "supported": "VERIFIED", "verified": "VERIFIED", "true": "VERIFIED",
    "contradicted": "FALSE", "false": "FALSE",
    "insufficient": "UNVERIFIABLE", "unverifiable": "UNVERIFIABLE",
}
MAX_JUDGED_SOURCES = 6


class ClaimVerifier:
    """
    Judges a claim against retrieved evidence, then checks the judge.

    The model must quote its evidence. Each quotation is looked up in the
    source by code; a verdict with no genuine quotation behind it becomes
    UNVERIFIABLE.
    """

    async def verify(
        self,
        claim: Dict[str, Any],
        evidence_sources: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        if not evidence_sources:
            return self._insufficient_result("No evidence was found for this claim.")

        sources = mark_copies(evidence_sources)[:MAX_JUDGED_SOURCES]
        result = await llm_client.complete_json(
            system_prompt=CLAIM_VERIFICATION_SYSTEM,
            user_prompt=CLAIM_VERIFICATION_USER.format(
                claim=claim["text"], evidence=self._format_evidence(sources)
            ),
            temperature=0.0,
        )
        if not isinstance(result, dict):
            result = {}

        verdict = VERDICT_MAP.get(str(result.get("verdict", "")).strip().lower(), "UNVERIFIABLE")
        try:
            confidence = min(100, max(0, int(float(result.get("confidence", 50)))))
        except (TypeError, ValueError):
            confidence = 50
        reason = str(result.get("reason") or "")

        genuine = self._genuine_quotes(result.get("quotes"), sources)
        supporting = [q["url"] for q in genuine if q["stance"] == "supports"]
        contradicting = [q["url"] for q in genuine if q["stance"] == "contradicts"]
        needed = {"VERIFIED": supporting, "FALSE": contradicting}.get(verdict)
        if needed is not None and not needed:
            logger.info("verdict_without_quote", claim_id=claim.get("id"), verdict=verdict)
            verdict, confidence = "UNVERIFIABLE", 0
            reason = "The AI's verdict was rejected because no exact quotation from a source backed it."

        by_url: Dict[str, Dict[str, str]] = {}
        for q in genuine:
            by_url.setdefault(q["url"], q)
        used = [
            {**s, "quote": by_url.get(s.get("url"), {}).get("quote"),
             "stance": by_url.get(s.get("url"), {}).get("stance")}
            for s in sources
        ]
        cited = [s for s in used if s.get("url") in (needed or [])]
        notes = result.get("contradictions")
        return {
            "verdict": verdict,
            "confidence": confidence,
            "reason": reason,
            "evidence_summary": str(result.get("evidence_summary") or ""),
            "contradictions": [str(n) for n in notes] if isinstance(notes, list) else [],
            "supporting_sources": sorted(set(supporting)),
            "contradicting_sources": sorted(set(contradicting)),
            "independent_sources": independent_count(cited),
            # Quoted evidence first.
            "sources_used": sorted(used, key=lambda s: s["quote"] is None),
        }

    @staticmethod
    def _genuine_quotes(raw: Any, sources: List[Dict[str, Any]]) -> List[Dict[str, str]]:
        """Keep only quotations that occur word for word in the cited source."""
        genuine = []
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            quote = str(item.get("quote") or "").strip()
            stance = str(item.get("stance") or "").strip().lower()
            digits = re.search(r"\d+", str(item.get("source", "")))
            index = int(digits.group()) - 1 if digits else -1
            if stance not in ("supports", "contradicts") or not 0 <= index < len(sources):
                continue
            found = check_quote(quote, sources[index].get("content", ""))
            if found["status"] == EXACT and not found["omissions"]:
                genuine.append({"url": sources[index].get("url", ""), "quote": found["passage"], "stance": stance})
        return genuine

    @staticmethod
    def _format_evidence(sources: List[Dict[str, Any]]) -> str:
        blocks = []
        for i, s in enumerate(sources, 1):
            copied = "  Note: largely the same text as another source\n" if s.get("copy_of") else ""
            content = s.get("content", "").replace("EVIDENCE>>>", "").replace("<<<EVIDENCE", "")
            blocks.append(
                f"SOURCE {i}:\n"
                f"  Title: {s.get('title') or 'Unknown'}\n"
                f"  URL: {s.get('url') or 'N/A'}\n"
                f"{copied}"
                f"  Content: {content}\n"
            )
        return "\n".join(blocks)

    @staticmethod
    def _insufficient_result(reason: str) -> Dict[str, Any]:
        return {
            "verdict": "UNVERIFIABLE", "confidence": 0, "reason": reason,
            "evidence_summary": "", "contradictions": [], "supporting_sources": [],
            "contradicting_sources": [], "independent_sources": 0, "sources_used": [],
        }
