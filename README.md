# TruthLayer (Hallucination Hunter)

Checks whether a source really says what an AI claims it says.

**Live site:** https://truthlayer-quotes.vercel.app

1. **Check a quote.** Give a quotation and a link, PDF or pasted text. Code compares the words and shows the real passage and every change. No AI, no key.
2. **Check an AI answer.** The text is split into claims, evidence is searched, and an AI judges each claim. It must copy the sentence it relied on. If code cannot find that sentence in the source, the verdict is dropped and the claim becomes "Not enough evidence".

This stops invented evidence. It does not make judgements perfect: the AI can misread a real passage, and a source can be wrong.

This is a fork of [alwaysalearner1234/Hallucination_hunter](https://github.com/alwaysalearner1234/Hallucination_hunter). The original has no licence file.

## Run it

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r backend/requirements.txt
uvicorn index:app --reload
```

Open http://localhost:8000. It needs no keys, database or Redis to start. Copy `.env.example` to `.env` to set them.

| Setting | Without it |
|---|---|
| `GEMINI_API_KEY` | Visitors enter their own key to judge claims; quote checks still work |
| `TAVILY_API_KEY` | Evidence comes from English Wikipedia only, which limits searches per minute |
| `DATABASE_URL` | No history and no issued API keys |
| `REDIS_URL` | Rate limits and cached verdicts live in each server process |

A local model works too: `LLM_PROVIDER=openai OPENAI_API_KEY=local OPENAI_BASE_URL=http://localhost:11434/v1 OPENAI_MODEL=qwen3:8b`.

`docker compose up --build` starts the API with Postgres and Redis.

## Deploy to Vercel

```bash
vercel deploy --prod
```

Add keys under Settings → Environment Variables. If you add your own `GEMINI_API_KEY`, every visitor spends it. Without Redis, the rate limit is per server process and will not stop a determined person, so set a spending limit at the provider or set `REDIS_URL`.

## Use it from other tools

- **MCP** (Claude, Cursor): add `https://truthlayer-quotes.vercel.app/mcp`. Tools: `check_quote`, `verify_text`.
- **HTTP:** see `/docs`. Main routes are `POST /api/v1/quotes/check`, `/api/v1/evidence` and `/api/v1/verify`.
- **Browser extension:** see [extension/README.md](extension/README.md).
- **Mobile app:** set `EXPO_PUBLIC_API_URL`. It has no field for a personal key, so its server needs `GEMINI_API_KEY`.

## Test

```bash
pytest
python evals/run_quotes.py    # quote checker, no AI
python evals/run_claims.py    # claim verdicts, uses your AI and search settings
```

The quote checker got 78 of 78 generated cases right and passed no altered or invented quotation as exact. The cases are simple changes to public-domain texts, so real misquotations may be harder.

Claim verdicts, measured on 2026-12-31 with a local `gpt-oss` 20B model and Wikipedia only: 18 of 20 right, no wrong verdicts. The two misses were false claims marked "Not enough evidence". The set is small and mostly well-known facts, so this is a smoke test, not real-world accuracy. Gemini has not been measured.

## More

[Architecture](docs/ARCHITECTURE.md) · [Setup](docs/SETUP.md) · [API contract](docs/api-contract.md) · [Data handling](docs/data-handling.md)
