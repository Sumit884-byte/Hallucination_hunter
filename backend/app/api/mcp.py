"""
Model Context Protocol endpoint (Streamable HTTP, stateless).

Lets assistants such as Claude or Cursor call TruthLayer as a tool.
"""
import json
from typing import Any, Dict, Optional

import structlog
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from app.core.security import require_api_key
from app.services.quote_service import check_one
from agent.tools.llm_client import LLMError, LLMNotConfigured

router = APIRouter()
logger = structlog.get_logger()

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
TOOLS = [
    {
        "name": "check_quote",
        "title": "Check a quotation",
        "description": "Check whether a quotation really appears in its source. Give the source as a public "
                       "URL or as text. Returns EXACT, ALTERED (with the changed words), NOT_FOUND or "
                       "SOURCE_UNREACHABLE. Uses text matching, not AI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "quote": {"type": "string", "description": "The quoted words"},
                "url": {"type": "string", "description": "Public web page or PDF"},
                "source_text": {"type": "string", "description": "The source text, if there is no URL"},
            },
            "required": ["quote"],
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "verify_text",
        "title": "Verify factual claims",
        "description": "Split text into claims and judge each against web evidence. A verdict is only given "
                       "when an exact quotation from a source backs it. Needs an AI key on the server or in "
                       "the X-LLM-Key header.",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string", "minLength": 10, "maxLength": 20000}},
            "required": ["text"],
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
]


def _error(id_: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def _tool_result(data: Any, is_error: bool = False) -> Dict[str, Any]:
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=1)
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


async def _call(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "check_quote":
        quote, url, source = (str(args.get(k) or "") for k in ("quote", "url", "source_text"))
        if len(quote) < 8 or len(quote) > 4000 or len(source) > 400_000 or not (url or source):
            return _tool_result("Give a quote of 8 to 4,000 characters and a url or source_text.", True)
        return _tool_result(await check_one(quote, url, source))

    text = str(args.get("text") or "")
    if not 10 <= len(text) <= 20000:
        return _tool_result("Give text between 10 and 20,000 characters.", True)
    from agent.agents.hallucination_hunter import HallucinationHunterAgent
    try:
        report = await HallucinationHunterAgent(mode="quick").verify(text)
    except (LLMError, LLMNotConfigured, TimeoutError) as e:
        return _tool_result(str(e), True)
    return _tool_result({
        "trust_score": report["trust_score"],
        "claims": [{
            "claim": c["text"], "verdict": c["verdict"], "reason": c["reasoning"],
            "correction": c["correction"],
            "evidence": [{"quote": s["quote"], "url": s["url"]} for s in c["sources"] if s.get("quote")],
        } for c in report["claims"]],
        "skipped_claims": report["skipped_claims"],
    })


async def handle(message: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or "method" not in message:
        return _error(None, -32600, "Invalid request")
    if "id" not in message:
        return None  # notification
    id_, method = message["id"], message["method"]
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    if method == "initialize":
        asked = params.get("protocolVersion")
        result = {
            "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "truthlayer", "title": "TruthLayer", "version": "2.0.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        if params.get("name") not in {t["name"] for t in TOOLS}:
            return _error(id_, -32602, "Unknown tool")
        args = params.get("arguments")
        try:
            result = await _call(params["name"], args if isinstance(args, dict) else {})
        except Exception as e:
            logger.error("mcp_tool_failed", tool=params["name"], error=type(e).__name__)
            result = _tool_result("The check failed. Please try again.", True)
    else:
        return _error(id_, -32601, "Method not found")
    return {"jsonrpc": "2.0", "id": id_, "result": result}


@router.post("/mcp")
async def mcp(request: Request, _key=Depends(require_api_key)):
    raw = await request.body()
    if len(raw) > 1_000_000:
        return JSONResponse(_error(None, -32600, "Request too large"), 413)
    try:
        message = json.loads(raw)
    except ValueError:
        return JSONResponse(_error(None, -32700, "Parse error"), 400)
    reply = await handle(message)
    if reply is None:
        return Response(status_code=202)
    return JSONResponse(reply)


@router.get("/mcp")
async def mcp_no_stream():
    return Response(status_code=405, headers={"Allow": "POST"})
