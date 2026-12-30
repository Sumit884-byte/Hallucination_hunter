"""
LLM client for Gemini or any OpenAI-compatible server (OpenAI, Groq, Ollama).

Plain HTTPS calls, no vendor SDK: the key is chosen per request, so a caller's
own key is never stored in a shared client object.
"""
import asyncio
import json
import re
from typing import Any, Dict

import httpx
import structlog
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from app.core.caller_keys import llm_key
from app.core.config import settings
from app.core.cost import estimate_tokens, record_llm

logger = structlog.get_logger()

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class LLMError(RuntimeError):
    """The model could not be used. The message is safe to show to a user."""


class LLMNotConfigured(ValueError):
    """No API key is available for this request."""


def _is_transient(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500 or exc.response.status_code == 429
    return isinstance(exc, httpx.TransportError) and not isinstance(exc, httpx.TimeoutException)


class LLMClient:
    @property
    def provider(self) -> str:
        return settings.LLM_PROVIDER

    async def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.1,
        max_tokens: int = 8192,
        json_mode: bool = False,
    ) -> str:
        """Send one completion request and return the text."""
        key = llm_key()
        if not key:
            raise LLMNotConfigured("No AI key is set. Add your own Gemini key to judge claims.")
        try:
            return await asyncio.wait_for(
                self._send(key, system_prompt, user_prompt, temperature, max_tokens, json_mode),
                timeout=settings.LLM_TIMEOUT_SECONDS,
            )
        except (asyncio.TimeoutError, httpx.TimeoutException):
            logger.error("llm_timeout", provider=self.provider)
            raise TimeoutError(f"The AI model did not answer within {settings.LLM_TIMEOUT_SECONDS} seconds.")
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            logger.error("llm_http_error", provider=self.provider, status=status)
            raise LLMError({
                400: "The AI provider rejected the request. Check that your key is valid.",
                401: "The AI provider rejected this key.",
                403: "This key is not allowed to use the AI model.",
                404: "The configured AI model is not available.",
                429: "The AI provider's usage limit was reached. Try again shortly.",
            }.get(status, "The AI provider is not responding properly. Try again shortly.")) from None
        except httpx.TransportError:
            logger.error("llm_unreachable", provider=self.provider)
            raise LLMError("The AI provider could not be reached.") from None

    @retry(
        stop=stop_after_attempt(2),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        retry=retry_if_exception(_is_transient),
        reraise=True,
    )
    async def _send(self, key, system_prompt, user_prompt, temperature, max_tokens, json_mode) -> str:
        if self.provider == "gemini":
            model = settings.GEMINI_MODEL
            url = GEMINI_URL.format(model=model)
            headers = {"x-goog-api-key": key}
            config: Dict[str, Any] = {"temperature": temperature, "maxOutputTokens": max_tokens}
            if json_mode:
                config["responseMimeType"] = "application/json"
            body = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": config,
            }
        elif self.provider == "openai":
            model = settings.OPENAI_MODEL
            url = settings.OPENAI_BASE_URL.rstrip("/") + "/chat/completions"
            headers = {"Authorization": f"Bearer {key}"}
            body = {
                "model": model, "temperature": temperature, "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
        else:
            raise LLMNotConfigured(f"Unknown LLM_PROVIDER: {self.provider}")

        async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT_SECONDS) as client:
            response = await client.post(url, headers=headers, json=body)
        response.raise_for_status()
        data = response.json()

        if self.provider == "gemini":
            candidates = data.get("candidates") or [{}]
            parts = (candidates[0].get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            usage = data.get("usageMetadata") or {}
            used = (usage.get("promptTokenCount"), usage.get("candidatesTokenCount"))
        else:
            text = data["choices"][0]["message"].get("content") or ""
            usage = data.get("usage") or {}
            used = (usage.get("prompt_tokens"), usage.get("completion_tokens"))
        if not text.strip():
            raise LLMError("The AI model returned an empty reply.")
        record_llm(
            used[0] or estimate_tokens(system_prompt + user_prompt),
            used[1] or estimate_tokens(text),
            model=model,
        )
        return text

    async def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.1,
    ) -> Dict[str, Any]:
        """Complete and parse JSON from response."""
        raw = await self.complete(system_prompt, user_prompt, temperature, json_mode=True)
        return self._parse_json(raw)

    def _parse_json(self, text: str) -> Dict[str, Any]:
        """Extract and parse JSON from LLM response, handling markdown code blocks."""
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
        # Strip markdown code fences
        clean = re.sub(r"```(?:json)?\s*", "", text).replace("```", "").strip()

        # Try direct parse
        try:
            return json.loads(clean)
        except json.JSONDecodeError:
            pass

        # Try extracting JSON object
        match = re.search(r"\{.*\}", clean, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass

        # Try extracting JSON array
        match = re.search(r"\[.*\]", clean, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass

        raise LLMError("The AI model returned a reply that could not be read.")


# Singleton
llm_client = LLMClient()
