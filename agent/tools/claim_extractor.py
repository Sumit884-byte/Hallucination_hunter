"""
Claim Extractor — splits AI text into discrete, verifiable factual claims.
"""
from typing import List, Dict, Any
import structlog
from agent.tools.llm_client import llm_client
from agent.prompts.prompts import CLAIM_EXTRACTION_SYSTEM, CLAIM_EXTRACTION_USER

logger = structlog.get_logger()


class ClaimExtractor:
    """
    Extracts individual factual claims from AI-generated text using LLM.
    Returns structured claim objects with type, importance, and entities.
    """

    async def extract(self, text: str) -> List[Dict[str, Any]]:
        """
        Extract verifiable factual claims from text.

        Args:
            text: AI-generated response text

        Returns:
            List of claim dicts with id, text, type, importance, entities
        """
        logger.info("claim_extraction_start", text_length=len(text))

        prompt = CLAIM_EXTRACTION_USER.format(text=text)

        result = await llm_client.complete_json(
            system_prompt=CLAIM_EXTRACTION_SYSTEM,
            user_prompt=prompt,
            temperature=0.0,
        )
        claims = result.get("claims", []) if isinstance(result, dict) else result

        normalized = []
        for claim in claims if isinstance(claims, list) else []:
            if not isinstance(claim, dict) or not str(claim.get("text") or "").strip():
                continue
            entities = claim.get("entities")
            normalized.append({
                # Our own ids: models sometimes repeat theirs.
                "id": f"claim_{len(normalized) + 1}",
                "text": str(claim["text"]).strip(),
                "type": self._normalize_type(str(claim.get("type") or "general")),
                "importance": self._normalize_importance(str(claim.get("importance") or "medium")),
                "entities": {
                    k: [str(x) for x in v] for k, v in entities.items() if isinstance(v, list)
                } if isinstance(entities, dict) else {},
            })

        logger.info("claim_extraction_complete", count=len(normalized))
        return normalized

    def _normalize_type(self, claim_type: str) -> str:
        valid_types = {
            "historical", "scientific", "geographical", "political",
            "economic", "financial", "medical", "technical", "statistical",
            "biographical", "legal", "current_events", "company_info",
            "product_info", "general"
        }
        t = claim_type.lower().replace(" ", "_").replace("-", "_")
        return t if t in valid_types else "general"

    def _normalize_importance(self, importance: str) -> str:
        valid = {"low", "medium", "high"}
        i = importance.lower()
        return i if i in valid else "medium"
