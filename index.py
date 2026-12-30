"""Vercel entry point: the FastAPI app plus the files in public/."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

if os.environ.get("VERCEL"):
    # Vercel sets x-real-ip itself, so it is safe to rate-limit by it.
    os.environ.setdefault("TRUST_PROXY_HEADERS", "true")
    os.environ.setdefault("APP_ENV", "production")
    # Finish with a clear message before Vercel's 120 s limit (vercel.json) cuts in.
    os.environ.setdefault("AGENT_TIMEOUT_SECONDS", "105")
    os.environ.setdefault("CLAIM_TIMEOUT_SECONDS", "80")
    os.environ.setdefault("LLM_TIMEOUT_SECONDS", "45")

from fastapi.staticfiles import StaticFiles  # noqa: E402

from app.main import app  # noqa: E402

if (ROOT / "public").is_dir():
    app.mount("/", StaticFiles(directory=ROOT / "public"), name="web")
