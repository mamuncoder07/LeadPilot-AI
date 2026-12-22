"""LLM client abstraction supporting Google Gemini (google-genai) and deterministic mocks."""

from dataclasses import dataclass, field
import time
from typing import Any, Callable, Optional, Protocol, Union

from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.config import get_settings


class LLMTransientError(RuntimeError):
    """Raised on transient LLM transport, timeout, or rate-limit errors."""


class LLMConfigurationError(RuntimeError):
    """Raised when Gemini credentials are missing or invalid."""


class LLMAuthError(LLMConfigurationError):
    """Raised on permanent authentication or permission errors (non-retryable)."""


@dataclass
class LLMCallResult:
    """Normalized response returned by any LLM client implementation."""

    raw_text: str
    model_name: str
    is_mocked: bool
    latency_ms: float = 0.0
    token_usage: dict[str, Any] = field(default_factory=dict)


class LLMClient(Protocol):
    """Protocol implemented by both live Gemini clients and test mocks."""

    model_name: str
    is_mocked: bool

    def generate_json(self, prompt: str) -> LLMCallResult:
        """Generate a raw JSON string response for the given prompt."""
        ...


class GeminiLLMClient:
    """Live Google Gemini client powered by the official google-genai SDK."""

    is_mocked: bool = False

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
    ) -> None:
        settings = get_settings()
        self._api_key = api_key if api_key is not None else settings.gemini_api_key
        self.model_name = model_name or settings.gemini_model
        self._client: Any = None

    def _get_client(self) -> Any:
        if not self._api_key or self._api_key.strip() in {"", "your_gemini_api_key_here"}:
            raise LLMConfigurationError(
                "GEMINI_API_KEY is not configured. Set a valid key in .env to enable live calls."
            )
        if self._client is None:
            from google import genai

            self._client = genai.Client(api_key=self._api_key)
        return self._client

    def list_available_models(self) -> list[str]:
        """Return Gemini model IDs visible to the configured API key."""
        client = self._get_client()
        models = []
        for model in client.models.list():
            name = getattr(model, "name", None)
            if name:
                models.append(name)
        return models

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
        retry=retry_if_exception_type(LLMTransientError),
    )
    def generate_json(self, prompt: str) -> LLMCallResult:
        """Call Gemini with JSON response mode and bounded retries on transient errors only."""
        from google.genai import types

        client = self._get_client()
        started = time.perf_counter()
        try:
            response = client.models.generate_content(
                model=self.model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.1,
                    response_mime_type="application/json",
                ),
            )
        except LLMConfigurationError:
            raise
        except Exception as exc:
            message = str(exc)
            lowered = message.lower()
            if any(
                marker in lowered
                for marker in (
                    "401",
                    "403",
                    "api_key_invalid",
                    "api key not valid",
                    "permission_denied",
                    "unauthenticated",
                    "invalid_argument",
                )
            ):
                raise LLMAuthError(f"Permanent Gemini API auth/request error: {message}") from exc
            if any(
                marker in lowered
                for marker in (
                    "429",
                    "503",
                    "504",
                    "timeout",
                    "timed out",
                    "temporarily",
                    "rate",
                    "connection",
                    "connecterror",
                    "getaddrinfo",
                )
            ):
                raise LLMTransientError(f"Transient Gemini API error: {message}") from exc
            raise RuntimeError(f"Gemini API call failed: {message}") from exc

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        raw_text = getattr(response, "text", None) or ""
        usage_meta = getattr(response, "usage_metadata", None)
        usage: dict[str, Any] = {}
        if usage_meta is not None:
            usage = {
                "prompt_tokens": getattr(usage_meta, "prompt_token_count", None),
                "output_tokens": getattr(usage_meta, "candidates_token_count", None),
                "total_tokens": getattr(usage_meta, "total_token_count", None),
            }

        return LLMCallResult(
            raw_text=raw_text,
            model_name=self.model_name,
            is_mocked=False,
            latency_ms=round(elapsed_ms, 2),
            token_usage=usage,
        )


MockStep = Union[str, Exception]


class MockLLMClient:
    """Deterministic mock LLM client supporting scripted responses and failure injection."""

    is_mocked: bool = True

    def __init__(
        self,
        responder: Optional[Callable[[str, int], str]] = None,
        responses: Optional[list[MockStep]] = None,
        model_name: str = "mock-gemini-2.5-flash",
        max_transient_retries: int = 3,
    ) -> None:
        self.model_name = model_name
        self._responder = responder
        self._responses: list[MockStep] = list(responses) if responses is not None else []
        self._max_transient_retries = max_transient_retries
        self.call_count = 0
        self.prompts_seen: list[str] = []

    def generate_json(self, prompt: str) -> LLMCallResult:
        """Return deterministic scripted output or simulate bounded transient retries."""
        attempt = 0
        while True:
            attempt += 1
            self.call_count += 1
            self.prompts_seen.append(prompt)

            if self._responses:
                step = self._responses.pop(0)
                if isinstance(step, Exception):
                    if isinstance(step, LLMTransientError) and attempt < self._max_transient_retries:
                        continue
                    raise step
                raw_text = step
            elif self._responder is not None:
                raw_text = self._responder(prompt, self.call_count)
            else:
                raw_text = "{}"

            return LLMCallResult(
                raw_text=raw_text,
                model_name=self.model_name,
                is_mocked=True,
                latency_ms=1.0,
                token_usage={"prompt_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            )
