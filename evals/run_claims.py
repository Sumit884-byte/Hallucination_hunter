"""
Measure verdicts against labelled claims, using the configured AI and search.

    python evals/run_claims.py [--start N] [--limit N]

The set is small and mostly easy, so treat the result as a smoke test and a
way to compare versions, not as real-world accuracy.
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

from agent.agents.hallucination_hunter import HallucinationHunterAgent  # noqa: E402
from app.core.config import settings  # noqa: E402


class OneClaim:
    """Skip extraction so each labelled claim is judged exactly as written."""

    async def extract(self, text):
        return [{"id": "claim_1", "text": text, "type": "general", "importance": "medium", "entities": {}}]


async def main(start: int, limit: int) -> None:
    rows = json.loads((ROOT / "evals" / "claims.json").read_text())[start:][:limit or None]
    gate = asyncio.Semaphore(settings.MAX_CLAIM_CONCURRENCY)

    async def one(row):
        async with gate:
            agent = HallucinationHunterAgent(mode="quick")
            agent.claim_extractor = OneClaim()
            c = (await agent.verify(row["claim"]))["claims"][0]
            print(f"{row['label']:>12} -> {c['verdict']:<12} {row['claim']}", file=sys.stderr, flush=True)
            return {**row, "got": c["verdict"], "reason": c["reasoning"],
                    "quotes": [s["quote"] for s in c["sources"] if s.get("quote")]}

    start = time.time()
    out = await asyncio.gather(*[one(r) for r in rows])
    judged = [r for r in out if r["got"] != "UNVERIFIABLE"]
    factual = [r for r in out if r["label"] != "UNVERIFIABLE"]
    false_ = [r for r in out if r["label"] == "FALSE"]
    summary = {
        "provider": settings.LLM_PROVIDER,
        "model": settings.GEMINI_MODEL if settings.LLM_PROVIDER == "gemini" else settings.OPENAI_MODEL,
        "claims": len(out),
        "correct": sum(r["got"] == r["label"] for r in out),
        "wrong_verdicts": sum(r["got"] != r["label"] for r in judged),
        "abstained_on_checkable": sum(r["got"] == "UNVERIFIABLE" for r in factual),
        "false_claims_caught": f"{sum(r['got'] == 'FALSE' for r in false_)}/{len(false_)}",
        "false_claims_passed_as_true": sum(r["got"] == "VERIFIED" for r in false_),
        "seconds": round(time.time() - start),
    }
    print(json.dumps(summary, indent=1))
    for r in out:
        if r["got"] != r["label"]:
            print(f"- expected {r['label']}, got {r['got']}: {r['claim']}\n    {r['reason'][:220]}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--start", type=int, default=0)
    p.add_argument("--limit", type=int, default=0)
    args = p.parse_args()
    asyncio.run(main(args.start, args.limit))
