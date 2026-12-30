"""
Verification Service — bridges API layer with the agent.
Handles DB persistence, SSE streaming, and error handling.
"""
import asyncio
import json
import uuid
from typing import Any, AsyncGenerator, Dict, Optional
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.cost import new_check, record_check_totals, summary as cost_summary
from app.models.models import (
    VerificationSession, Claim, Source, Evidence, AgentRun
)
from app.schemas.schemas import VerifiedAnswerResponse, VerifyRequest
from agent.tools.llm_client import LLMError, llm_client
from agent.prompts.prompts import VERIFIED_ANSWER_SYSTEM, VERIFIED_ANSWER_USER

logger = structlog.get_logger()


def _get_agent(mode: str):
    """Lazy import to avoid circular imports."""
    from agent.agents.hallucination_hunter import HallucinationHunterAgent
    return HallucinationHunterAgent(mode=mode)


def _failure(task: "asyncio.Task") -> Dict[str, str]:
    """User-safe description of why the agent stopped early."""
    exc = None if task.cancelled() else task.exception()
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return {"message": str(exc) or "The check timed out.", "code": "TIMEOUT"}
    if isinstance(exc, ValueError):
        return {"message": str(exc), "code": "INVALID_INPUT"}
    if isinstance(exc, LLMError):
        return {"message": str(exc), "code": "AI_ERROR"}
    if exc is not None:
        logger.error("agent_failed", error=type(exc).__name__)
    return {"message": "The check failed. Please try again.", "code": "AGENT_ERROR"}


class VerificationService:

    async def create_session(
        self,
        db: AsyncSession,
        request: VerifyRequest,
        user_id: Optional[str] = None,
        api_key_id=None,
    ) -> VerificationSession:
        session = VerificationSession(
            id=uuid.uuid4(),
            user_id=user_id,
            api_key_id=api_key_id,
            input_text=request.text,
            source_type=request.source_type.value,
            mode=request.mode.value,
            status="pending",
        )
        if db is not None:
            db.add(session)
            await db.flush()
        return session

    async def verify_with_stream(
        self,
        session_id: str,
        text: str,
        mode: str,
        db: AsyncSession,
    ) -> AsyncGenerator[str, None]:
        """
        Run verification and yield SSE events as the agent progresses.

        Extension-friendly framing: an initial `retry` hint plus a connected
        comment (so clients know the stream is live), periodic keepalive
        comments for proxies that buffer idle streams, and a guaranteed
        terminal `complete` or `error` event (the stream never just hangs).
        """
        agent = _get_agent(mode)
        new_check()
        events_queue: asyncio.Queue = asyncio.Queue()

        async def on_progress(event: str, data: Dict):
            await events_queue.put((event, data))

        # Run agent in background task
        agent_task = asyncio.create_task(
            agent.verify(text, progress_callback=on_progress)
        )
        # Wake the loop at once when the agent stops, even if it failed.
        agent_task.add_done_callback(lambda _: events_queue.put_nowait((None, None)))

        # Tell the client how long to wait before reconnecting, if it drops.
        yield "retry: 10000\n: connected\n\n"

        try:
            while True:
                try:
                    event, data = await asyncio.wait_for(events_queue.get(), timeout=10.0)
                    if event is None:
                        yield f"data: {json.dumps({'event': 'error', 'data': _failure(agent_task)})}\n\n"
                        break
                    sse_data = json.dumps({"event": event, "data": data, "session_id": session_id})
                    yield f"data: {sse_data}\n\n"

                    if event == "complete":
                        # Persist to DB
                        await self._persist_results(db, session_id, data)
                        await record_check_totals(
                            {**cost_summary(), "session_id": session_id}
                        )
                        break

                except asyncio.TimeoutError:
                    # Send keepalive (prevents proxy/ext buffering timeouts)
                    yield ": keepalive\n\n"

        except Exception as e:
            logger.error("sse_stream_error", session_id=session_id, error=str(e))
            payload = {"message": "The check stopped unexpectedly. Please try again.", "code": "STREAM_ERROR"}
            yield f"data: {json.dumps({'event': 'error', 'data': payload})}\n\n"
        finally:
            if not agent_task.done():
                agent_task.cancel()

    async def verify_sync(
        self,
        session_id: str,
        text: str,
        mode: str,
        db: AsyncSession,
    ) -> Dict[str, Any]:
        """Run verification synchronously (no streaming)."""
        agent = _get_agent(mode)
        new_check()

        try:
            result = await asyncio.wait_for(
                agent.verify(text),
                timeout=settings.AGENT_TIMEOUT_SECONDS,
            )
            result["cost"] = cost_summary()
            await record_check_totals({**result["cost"], "session_id": session_id})
            await self._persist_results(db, session_id, result)
            return result
        except asyncio.TimeoutError:
            raise TimeoutError(
                f"Verification timed out after {settings.AGENT_TIMEOUT_SECONDS}s"
            )

    async def verified_answer(
        self,
        db: AsyncSession,
        original_text: str,
        session_id: Optional[str] = None,
        mode: str = "standard",
        api_key_id=None,
    ) -> VerifiedAnswerResponse:
        """
        Rewrite text using its verification results.

        A finished check is reused when it belongs to the caller and covers
        the same text. Otherwise a new check runs.
        """
        result = await self._stored_result(db, session_id, original_text, api_key_id)
        if result is None:
            session = await self.create_session(
                db, VerifyRequest(text=original_text, mode=mode), api_key_id=api_key_id
            )
            session_id = str(session.id)
            result = await self.verify_sync(session_id=session_id, text=original_text, mode=mode, db=db)

        lines = []
        for c in result["claims"]:
            line = f"- [{c['verdict']}] {c['text']}"
            if c.get("correction"):
                line += f" (corrected: {c['correction']})"
            urls = [s["url"] for s in c.get("sources", []) if s.get("stance")]
            lines.append(line + (f" [source: {urls[0]}]" if urls else ""))

        rewritten = original_text
        if any(c["verdict"] != "VERIFIED" for c in result["claims"]):
            rewritten = (await llm_client.complete(
                system_prompt=VERIFIED_ANSWER_SYSTEM,
                user_prompt=VERIFIED_ANSWER_USER.format(
                    original_text=original_text, verification_results="\n".join(lines)
                ),
                temperature=0.1,
            )).strip()

        return VerifiedAnswerResponse(
            rewritten_text=rewritten,
            verification_id=session_id,
            trust_score=result.get("trust_score"),
            total_claims=result.get("total_claims", 0),
            verified=result.get("verified", 0),
            false=result.get("false", 0),
            unverifiable=result.get("unverifiable", 0),
        )

    async def _stored_result(self, db, session_id, text, api_key_id) -> Optional[Dict[str, Any]]:
        if db is None or not session_id:
            return None
        try:
            key = uuid.UUID(session_id)
        except ValueError:
            return None
        found = await db.execute(
            select(VerificationSession)
            .where(VerificationSession.id == key)
            .options(
                selectinload(VerificationSession.claims)
                .selectinload(Claim.evidence)
                .selectinload(Evidence.source)
            )
        )
        s = found.scalars().first()
        if s is None or s.status != "complete" or s.api_key_id != api_key_id or s.input_text != text:
            return None
        stance = {True: "supports", False: "contradicts"}
        return {
            "trust_score": s.trust_score, "total_claims": s.total_claims, "verified": s.verified_count,
            "false": s.false_count, "unverifiable": s.unverifiable_count,
            "claims": [{
                "text": c.text, "verdict": c.verdict, "correction": c.correction,
                "sources": [{"url": e.source.url, "stance": stance.get(e.supports_claim)} for e in c.evidence],
            } for c in sorted(s.claims, key=lambda c: c.claim_index)],
        }

    async def _persist_results(
        self,
        db: AsyncSession,
        session_id: str,
        report: Dict[str, Any],
    ):
        """Save verification results to PostgreSQL (skipped without storage)."""
        if db is None:
            return
        try:
            # Update session
            from sqlalchemy import update
            await db.execute(
                update(VerificationSession)
                .where(VerificationSession.id == session_id)
                .values(
                    trust_score=report.get("trust_score"),
                    total_claims=report.get("total_claims", 0),
                    verified_count=report.get("verified", 0),
                    false_count=report.get("false", 0),
                    unverifiable_count=report.get("unverifiable", 0),
                    status="complete",
                    processing_time_ms=report.get("processing_time_ms"),
                )
            )

            # Persist sources (upsert)
            source_id_map = {}
            for src in report.get("all_sources", []):
                url = src.get("url", "")
                if not url:
                    continue
                existing = await db.execute(
                    select(Source).where(Source.url == url)
                )
                source_obj = existing.scalars().first()
                if not source_obj:
                    source_obj = Source(
                        url=url,
                        title=src.get("title"),
                        publisher=src.get("publisher"),
                        source_type=src.get("source_type"),
                        quality_score=src.get("quality_score"),
                        quality_reasons=src.get("quality_reasons", []),
                    )
                    db.add(source_obj)
                    await db.flush()
                source_id_map[url] = source_obj.id

            # Persist claims + evidence
            for claim_data in report.get("claims", []):
                claim_obj = Claim(
                    session_id=session_id,
                    claim_index=claim_data.get("claim_index", 0),
                    text=claim_data["text"],
                    claim_type=claim_data.get("claim_type"),
                    importance=claim_data.get("importance"),
                    verdict=claim_data.get("verdict"),
                    confidence=claim_data.get("confidence"),
                    severity=claim_data.get("severity"),
                    reasoning=claim_data.get("reasoning"),
                    correction=claim_data.get("correction"),
                    correction_evidence=claim_data.get("correction_evidence"),
                )
                db.add(claim_obj)
                await db.flush()

                # Persist evidence
                for src in claim_data.get("sources", []):
                    url = src.get("url", "")
                    source_id = source_id_map.get(url)
                    if source_id:
                        ev = Evidence(
                            claim_id=claim_obj.id,
                            source_id=source_id,
                            snippet=(src.get("quote") or src.get("content", ""))[:2000],
                            relevance_score=src.get("score"),
                            supports_claim={"supports": True, "contradicts": False}.get(src.get("stance")),
                        )
                        db.add(ev)

            await db.commit()
            logger.info("results_persisted", session_id=session_id)

        except Exception as e:
            logger.error("persist_error", session_id=session_id, error=str(e))
            await db.rollback()


verification_service = VerificationService()
