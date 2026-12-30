from typing import Annotated, List

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    # App
    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"
    BACKEND_CORS_ORIGINS: Annotated[List[str], NoDecode] = ["*"]

    # LLM
    GEMINI_API_KEY: str = ""
    OPENAI_API_KEY: str = ""
    LLM_PROVIDER: str = "gemini"  # gemini | openai (any OpenAI-compatible server)
    GEMINI_MODEL: str = "gemini-3.8-flash"
    OPENAI_MODEL: str = "gpt-4o-mini"
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    # Let callers send their own key per request (X-LLM-Key / X-Search-Key).
    ALLOW_CALLER_KEYS: bool = True

    # Search
    TAVILY_API_KEY: str = ""
    # Without a search key, evidence comes from Wikipedia. Its operators ask for
    # a User-Agent with contact details; set your own when you host this.
    WIKIPEDIA_USER_AGENT: str = "TruthLayer/2.0 (claim verification)"
    WIKIPEDIA_MAX_WAIT_SECONDS: int = 12

    # Database
    # Empty = run without storage: checks work, nothing is saved.
    DATABASE_URL: str = ""
    POSTGRES_USER: str = "hh_user"
    POSTGRES_PASSWORD: str = "hh_password"
    POSTGRES_DB: str = "hallucination_hunter"
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432

    # Redis
    # Empty = per-process memory for the cache and rate limiter.
    REDIS_URL: str = ""

    # Security
    JWT_SECRET: str = "change_this_in_production"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 43200  # 30 days

    # Per-install API keys (Phase 1, Week 2). Off in dev/test so the
    # mobile guest flow and existing tests keep working without a key;
    # staging/production set REQUIRE_API_KEY=true.
    REQUIRE_API_KEY: bool = False

    # Agent
    MAX_RETRIEVAL_ITERATIONS: int = 3
    MAX_SOURCES_PER_CLAIM: int = 5
    MAX_CLAIMS_PER_CHECK: int = 15
    AGENT_TIMEOUT_SECONDS: int = 120

    # Phase 1, Week 3: parallel claim verification + per-claim budget.
    MAX_CLAIM_CONCURRENCY: int = 4
    CLAIM_TIMEOUT_SECONDS: int = 90

    # Phase 1, Week 4: downstream timeouts (seconds).
    SEARCH_TIMEOUT_SECONDS: int = 30
    LLM_TIMEOUT_SECONDS: int = 60

    # Rate limiting
    RATE_LIMIT_REQUESTS_PER_MINUTE: int = 20
    RATE_LIMIT_ENABLED: bool = True
    MAX_INPUT_LENGTH: int = 50000
    MAX_FILE_SIZE_MB: int = 10

    # Phase 2, Week 6: per-claim verdict cache (Redis, fail-open).
    VERDICT_CACHE_TTL_SECONDS: int = 604800  # 7 days

    # Phase 2, Week 8: error tracking + cost dashboard.
    SENTRY_DSN: str = ""
    SENTRY_TRACES_SAMPLE_RATE: float = 0.1
    COST_USD_PER_1K_INPUT_TOKENS: float = 0.00035
    COST_USD_PER_1K_OUTPUT_TOKENS: float = 0.00105
    COST_USD_PER_SEARCH: float = 0.005

    # Phase 2, Week 9: pool + Redis tuning knobs.
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    REDIS_SOCKET_TIMEOUT: int = 5

    # Behind a proxy that sets the client address itself (e.g. Vercel).
    TRUST_PROXY_HEADERS: bool = False

    @field_validator("BACKEND_CORS_ORIGINS", mode="before")
    @classmethod
    def _split_origins(cls, value):
        """Accept the comma-separated form used in .env.example, or JSON."""
        if isinstance(value, str):
            if value.strip().startswith("["):
                import json
                return json.loads(value)
            return [v.strip() for v in value.split(",") if v.strip()]
        return value

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", case_sensitive=True, extra="ignore"
    )


settings = Settings()
