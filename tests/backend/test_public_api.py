"""Quote API, safe fetching, MCP, caller keys and storage-free running."""
import json

import httpx
import pytest
import pytest_asyncio

from app.core import caller_keys, config
from app.core.redis_client import MemoryStore, set_redis
from app.main import app
from app.services import page_fetcher
from app.services.quote_service import find_quotes


@pytest_asyncio.fixture
async def client():
    set_redis(MemoryStore())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c
    set_redis(None)


SRC = "The committee found that the plan was sound but that its cost had been understated by 12 per cent."


class TestQuoteApi:
    async def test_statuses(self, client):
        r = await client.post("/api/v1/quotes/check", json={"items": [
            {"quote": "its cost had been understated by 12 per cent", "source_text": SRC},
            {"quote": "its cost had been overstated by 12 per cent", "source_text": SRC},
        ]})
        assert r.status_code == 200
        assert [x["status"] for x in r.json()["results"]] == ["EXACT", "ALTERED"]

    async def test_needs_a_source(self, client):
        assert (await client.post("/api/v1/quotes/check", json={"items": [{"quote": "some quoted words"}]})).status_code == 422

    def test_finds_quotes_with_links(self):
        got = find_quotes('He wrote \u201cthe plan was entirely sound\u201d ([report](https://x.org/a)). "Another long quote here" https://y.org/b.')
        assert [g["url"] for g in got] == ["https://x.org/a", "https://y.org/b"]


class TestSafeFetch:
    @pytest.mark.parametrize("url", [
        "http://127.0.0.1/", "http://localhost/", "http://169.254.169.254/latest/meta-data/", "http://[::1]/",
        "http://10.0.0.1/", "http://2130706433/", "http://[::ffff:127.0.0.1]/", "file:///etc/passwd",
        "http://user:pw@example.com/", "http://example.com:6379/", "ftp://example.com/x", "not a url",
    ])
    async def test_private_and_odd_addresses_refused(self, url):
        with pytest.raises(page_fetcher.FetchError):
            await page_fetcher.fetch_text(url)

    async def test_redirect_to_private_address_refused(self, monkeypatch):
        real = page_fetcher._public_address

        async def lookup(host, port):
            return "93.184.215.14" if host == "ok.test" else await real(host, port)

        def reply(request):
            return httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})
        original = httpx.AsyncClient
        monkeypatch.setattr(page_fetcher, "_public_address", lookup)
        monkeypatch.setattr(page_fetcher.httpx, "AsyncClient",
                            lambda **k: original(transport=httpx.MockTransport(reply), **{x: y for x, y in k.items() if x != "trust_env"}))
        with pytest.raises(page_fetcher.FetchError, match="public"):
            await page_fetcher.fetch_text("http://ok.test/")

    def test_html_to_text(self):
        title, text = page_fetcher.html_to_text(
            "<html><head><title>T</title><style>x{}</style></head><body><p>One <b>two</b>[3] three</p><script>bad()</script></body>")
        assert title == "T" and text == "One two three"


class TestMcp:
    async def _rpc(self, client, method, params=None, id_=1):
        return await client.post("/mcp", json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})

    async def test_handshake_and_tools(self, client):
        r = (await self._rpc(client, "initialize", {"protocolVersion": "2025-06-18"})).json()["result"]
        assert r["protocolVersion"] == "2025-06-18"
        tools = (await self._rpc(client, "tools/list")).json()["result"]["tools"]
        assert {t["name"] for t in tools} == {"check_quote", "verify_text"}
        assert (await client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})).status_code == 202

    async def test_call_and_errors(self, client):
        r = (await self._rpc(client, "tools/call", {"name": "check_quote", "arguments": {
            "quote": "the plan was sound", "source_text": SRC}})).json()["result"]
        assert json.loads(r["content"][0]["text"])["status"] == "EXACT" and not r["isError"]
        assert (await self._rpc(client, "nope")).json()["error"]["code"] == -32601
        assert (await client.post("/mcp", content=b"{")).status_code == 400


class TestCallerKeys:
    async def test_key_is_per_request_and_used(self, client, monkeypatch):
        from agent.tools import claim_extractor
        monkeypatch.setattr(config.settings, "GEMINI_API_KEY", "")
        seen = []

        async def fake(**kwargs):
            seen.append(caller_keys.llm_key())
            return {"claims": []}
        monkeypatch.setattr(claim_extractor.llm_client, "complete_json", fake)
        await client.post("/api/v1/claims/extract", json={"text": "The sky is blue."}, headers={"X-LLM-Key": "abc"})
        await client.post("/api/v1/claims/extract", json={"text": "The sky is blue."})
        assert seen == ["abc", ""]

    async def test_missing_key_is_explained(self, client, monkeypatch):
        monkeypatch.setattr(config.settings, "GEMINI_API_KEY", "")
        r = await client.post("/api/v1/verify", json={"text": "The Earth orbits the Sun."})
        assert r.status_code == 422 and "key" in r.json()["detail"].lower()

    async def test_stream_always_ends_with_an_event(self, client, monkeypatch):
        monkeypatch.setattr(config.settings, "GEMINI_API_KEY", "")
        r = await client.post("/api/v1/verify/stream", json={"text": "The Earth orbits the Sun."})
        assert '"event": "error"' in r.text and "INVALID_INPUT" in r.text

    async def test_stream_with_no_claims_completes(self, client, monkeypatch):
        from agent.tools import claim_extractor

        async def none(**kwargs):
            return {"claims": []}
        monkeypatch.setattr(claim_extractor.llm_client, "complete_json", none)
        r = await client.post("/api/v1/verify/stream", json={"text": "Hello, how are you today?"})
        assert '"event": "complete"' in r.text


class TestSettings:
    def test_env_example_loads(self, tmp_path, monkeypatch):
        """The documented setup used to crash on the comma-separated origins."""
        from pathlib import Path
        root = Path(__file__).resolve().parents[2]
        s = config.Settings(_env_file=root / ".env.example")
        assert s.BACKEND_CORS_ORIGINS == ["http://localhost:8081", "exp://localhost:8081"]
        assert s.MAX_INPUT_LENGTH == 50000


class TestMemoryLimiter:
    async def test_budget_applies_without_redis(self, client, monkeypatch):
        monkeypatch.setattr(config.settings, "RATE_LIMIT_REQUESTS_PER_MINUTE", 2)
        body = {"items": [{"quote": "the plan was sound", "source_text": SRC}]}
        codes = [(await client.post("/api/v1/quotes/check", json=body, headers={"X-API-Key": f"k{i}"})).status_code for i in range(3)]
        assert codes == [200, 200, 429]
