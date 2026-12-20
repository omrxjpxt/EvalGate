from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.config import get_settings
from app.providers.base import RetryableProviderError
from app.providers.gemini import (
    DEFAULT_GEMINI_MODEL,
    SUPPORTED_GEMINI_MODELS,
    GeminiProvider,
    estimate_gemini_cost,
    extract_gemini_text,
    extract_gemini_usage,
    parse_retry_after_seconds,
)
from app.services.graders import grade_case


def _synthetic_gemini_key() -> str:
    return "".join(["AI", "zaSy", secrets.token_hex(16)])


async def test_providers_status_returns_live_gemini_catalog(
    client: AsyncClient,
    seeded_api_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    fake_key = _synthetic_gemini_key()
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(fake_key))

    headers = {"Authorization": f"Bearer {seeded_api_key}"}
    resp = await client.get("/api/v1/providers/status", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    gemini = next(p for p in body["providers"] if p["id"] == "gemini")
    assert gemini["configured"] is True
    assert gemini["defaultModel"] == DEFAULT_GEMINI_MODEL == "gemini-3.5-flash-lite"
    assert gemini["supportedModels"] == list(SUPPORTED_GEMINI_MODELS)
    assert "gemini-2.0-flash" not in gemini["supportedModels"]
    assert fake_key not in resp.text


def test_gemini_costing_usage_and_thinking_parts() -> None:
    # 1M input + 1M output checks exact per-1M pricing map.
    assert estimate_gemini_cost("gemini-3.5-flash-lite", 1_000_000, 1_000_000) == 2.8
    assert estimate_gemini_cost("gemini-helium", 1_000_000, 1_000_000) == 9.0
    assert estimate_gemini_cost("gemini-4-hydrogen", 1_000_000, 1_000_000) == 9.0
    assert estimate_gemini_cost("gemini-3.8-flash", 1_000_000, 1_000_000) == 4.5
    assert estimate_gemini_cost("gemini-4-neon", 1_000_000, 1_000_000) == 18.0
    assert estimate_gemini_cost("gemini-4-carbon", 1_000_000, 1_000_000) == 24.0

    # Thinking part is excluded from final text, thoughtsTokenCount included in completion total.
    payload = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"thought": True, "text": "internal scratchpad"},
                        {"text": '{"severity":"high"}'},
                    ]
                }
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 200,
            "candidatesTokenCount": 50,
            "thoughtsTokenCount": 120,
        },
    }
    assert extract_gemini_text(payload) == '{"severity":"high"}'
    assert extract_gemini_usage(payload) == (200, 170)


def test_parse_retry_after_seconds_handles_numeric_date_and_cap() -> None:
    assert parse_retry_after_seconds("5") == 5.0
    assert parse_retry_after_seconds("999") == 30.0
    assert parse_retry_after_seconds("-3") == 0.0
    assert parse_retry_after_seconds("invalid") is None
    assert parse_retry_after_seconds(None) is None

    future_dt = datetime.now(UTC) + timedelta(seconds=8)
    parsed = parse_retry_after_seconds(format_datetime(future_dt, usegmt=True))
    assert parsed is not None
    assert 4.0 <= parsed <= 10.0


async def test_gemini_provider_429_retry_after_and_usage_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    fake_key = _synthetic_gemini_key()
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(fake_key))

    provider = GeminiProvider()
    endpoint = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post(endpoint).mock(
            return_value=httpx.Response(
                429,
                headers={"Retry-After": "45"},
                text=f"Quota exceeded for key {fake_key}",
            )
        )
        with pytest.raises(RetryableProviderError) as exc_info:
            await provider.generate(
                case_key="TC-001",
                title="Quota test",
                category="json-schema",
                question="Return triage JSON",
                context_hint="incident",
                expected_facts=["severity"],
                contract_type="JSON Schema",
                json_schema={"type": "object"},
                model="gemini-3.5-flash-lite",
                chunking="baseline-v1",
                branch="main",
                commit_sha="abc1234",
            )
    assert exc_info.value.status_code == 429
    # Bounded strictly at 30.0s cap and secret redacted.
    assert exc_info.value.retry_after_sec == 30.0
    assert fake_key not in str(exc_info.value)

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post(endpoint).mock(
            return_value=httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"thought": True, "text": "thinking..."},
                                    {"text": '{"severity":"low","summary":"ok"}'},
                                ]
                            }
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 500,
                        "candidatesTokenCount": 100,
                        "thoughtsTokenCount": 50,
                    },
                },
            )
        )
        res = await provider.generate(
            case_key="TC-002",
            title="Success test",
            category="json-schema",
            question="Return triage JSON",
            context_hint="incident",
            expected_facts=["severity"],
            contract_type="JSON Schema",
            json_schema={"type": "object"},
            model="gemini-3.5-flash-lite",
            chunking="baseline-v1",
            branch="main",
            commit_sha="abc1234",
        )
    assert res.output == '{"severity":"low","summary":"ok"}'
    assert res.prompt_tokens == 500
    assert res.completion_tokens == 150
    assert res.latency_ms >= 1
    assert res.cost_usd == estimate_gemini_cost("gemini-3.5-flash-lite", 500, 150)
    assert res.cost_usd > 0


async def test_stage2_rubric_judge_live_fenced_retry_and_heuristic_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    fake_key = _synthetic_gemini_key()
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(fake_key))
    monkeypatch.setattr(settings, "evalgate_judge_model", "gemini-3.5-flash-lite")

    schema = {
        "type": "object",
        "required": ["severity", "summary", "recommended_action"],
        "properties": {
            "severity": {"type": "string"},
            "summary": {"type": "string"},
            "recommended_action": {"type": "string"},
        },
        "additionalProperties": False,
    }
    candidate_output = json.dumps(
        {
            "severity": "high",
            "summary": "Database connection pool exhausted during spike.",
            "recommended_action": "Increase pool size and inspect slow queries.",
        }
    )
    judge_url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-3.5-flash-lite:generateContent"
    )

    sleep_mock = AsyncMock()
    monkeypatch.setattr("app.services.graders.asyncio.sleep", sleep_mock)

    # 1. Live judge retries once on 429 and parses thought + markdown-fenced JSON -> "llm".
    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post(judge_url).mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "2"}, text="rate limited"),
                httpx.Response(
                    200,
                    json={
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {"thought": True, "text": "Checking rubric."},
                                        {
                                            "text": (
                                                '```json\n{"score": 4.7, "rationale": '
                                                f'"Clear triage; scrubbed {fake_key}"}}\n```'
                                            )
                                        },
                                    ]
                                }
                            }
                        ]
                    },
                ),
            ]
        )
        outcome_llm = await grade_case(
            case_key="TC-001",
            question="Triage DB exhaustion incident.",
            context_hint="incident triage",
            expected_facts=["high severity", "pool exhausted", "increase pool"],
            contract_type="JSON Schema",
            json_schema=schema,
            rubric="Score completeness and actionability.",
            output=candidate_output,
            provider_name="gemini",
            strict_json_schema=True,
            require_grounded_citations=False,
        )
    assert route.call_count == 2
    sleep_mock.assert_awaited_once_with(2.0)
    assert outcome_llm.judge_source == "llm"
    assert outcome_llm.judge_score == 4.7
    assert outcome_llm.verdict == "PASS"
    assert fake_key not in outcome_llm.judge_rationale
    assert "[REDACTED]" in outcome_llm.judge_rationale

    # 2. Upstream judge failure falls back cleanly -> "heuristic".
    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post(judge_url).mock(return_value=httpx.Response(500, text="boom"))
        outcome_fallback = await grade_case(
            case_key="TC-001",
            question="Triage DB exhaustion incident.",
            context_hint="incident triage",
            expected_facts=["high severity", "pool exhausted", "increase pool"],
            contract_type="JSON Schema",
            json_schema=schema,
            rubric="Score completeness and actionability.",
            output=candidate_output,
            provider_name="gemini",
            strict_json_schema=True,
            require_grounded_citations=False,
        )
    assert outcome_fallback.judge_source == "heuristic"
    assert outcome_fallback.verdict == "PASS"

    # 3. Missing GEMINI_API_KEY skips live call -> "heuristic".
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(""))
    outcome_no_key = await grade_case(
        case_key="TC-001",
        question="Triage DB exhaustion incident.",
        context_hint="incident triage",
        expected_facts=["high severity", "pool exhausted", "increase pool"],
        contract_type="JSON Schema",
        json_schema=schema,
        rubric="Score completeness and actionability.",
        output=candidate_output,
        provider_name="gemini",
        strict_json_schema=True,
        require_grounded_citations=False,
    )
    assert outcome_no_key.judge_source == "heuristic"
