"""Minimal live Gemini API connectivity test (skipped cleanly if no API key is configured)."""

import os

import pytest

from app.agents.llm_client import GeminiLLMClient
from app.config import get_settings


@pytest.mark.live_gemini
def test_live_gemini_connectivity_and_json_generation() -> None:
    settings = get_settings()
    api_key = os.getenv("GEMINI_API_KEY") or settings.gemini_api_key
    if not api_key or api_key.strip() in {"", "your_gemini_api_key_here"}:
        pytest.skip("GEMINI_API_KEY is not configured; live Gemini API test skipped.")

    client = GeminiLLMClient(api_key=api_key, model_name=settings.gemini_model)
    result = client.generate_json('Return ONLY valid JSON: {"status":"ok","service":"LeadPilot"}')
    assert result.is_mocked is False
    assert '"ok"' in result.raw_text
