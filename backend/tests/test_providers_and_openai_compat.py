from __future__ import annotations

import socket

import httpx
import pytest
import respx
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.core.ssrf import SSRFValidationError, prepare_pinned_target
from app.providers.base import ProviderError
from app.providers.openai_compatible import OpenAICompatibleProvider


async def test_providers_status_reflects_config_and_redacts_secrets(
    client: AsyncClient,
    seeded_api_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    fake_gemini = "".join(["AI", "zaSyTestProviderStatusSecret1234567"])
    fake_openai = "".join(["sk", "-TestOpenAIStatusSecret1234567890"])
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(""))
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(""))
    monkeypatch.setattr(settings, "openai_compatible_api_key", SecretStr(""))
    monkeypatch.setattr(
        settings, "openai_compatible_base_url", "https://user:pass@gateway.example.com/v1?key=leak"
    )
    monkeypatch.setattr(settings, "evalgate_allow_local_targets", False)

    headers = {"Authorization": f"Bearer {seeded_api_key}"}
    resp = await client.get("/api/v1/providers/status", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["allowLocalTargets"] is False
    by_id = {p["id"]: p for p in body["providers"]}
    assert by_id["gemini"]["configured"] is False
    assert by_id["http-endpoint"]["configured"] is True
    assert by_id["mock-deterministic"]["configured"] is True
    assert by_id["mock-deterministic"]["simulated"] is True
    assert by_id["openai-compatible"]["configured"] is True
    assert by_id["openai-compatible"]["defaultBaseUrl"] == "https://gateway.example.com/v1"
    assert "pass" not in resp.text
    assert "leak" not in resp.text

    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(fake_gemini))
    monkeypatch.setattr(settings, "openai_compatible_api_key", SecretStr(fake_openai))
    resp2 = await client.get("/api/v1/providers/status", headers=headers)
    assert resp2.status_code == 200
    by_id2 = {p["id"]: p for p in resp2.json()["providers"]}
    assert by_id2["gemini"]["configured"] is True
    assert fake_gemini not in resp2.text
    assert fake_openai not in resp2.text


async def test_post_runs_preflight_rejects_unconfigured_gemini_and_openai(
    client: AsyncClient,
    seeded_api_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(""))
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(""))
    monkeypatch.setattr(settings, "openai_compatible_api_key", SecretStr(""))
    monkeypatch.setattr(settings, "openai_compatible_base_url", "")
    monkeypatch.setattr(settings, "evalgate_allow_local_targets", False)
    headers = {"Authorization": f"Bearer {seeded_api_key}"}

    gem_resp = await client.post(
        "/api/v1/runs",
        headers=headers,
        json={
            "branch": "main",
            "commitSha": "gem001",
            "provider": "gemini",
            "model": "gemini-2.0-flash",
            "chunking": "regex-512",
        },
    )
    assert gem_resp.status_code == 422
    assert "GEMINI_API_KEY" in gem_resp.json()["error"]["message"]

    oai_resp = await client.post(
        "/api/v1/runs",
        headers=headers,
        json={
            "branch": "main",
            "commitSha": "oai001",
            "provider": "openai-compatible",
            "model": "gpt-4o-mini",
            "chunking": "regex-512",
        },
    )
    assert oai_resp.status_code == 422
    assert "OPENAI" in oai_resp.json()["error"]["message"]

    oai_ssrf = await client.post(
        "/api/v1/runs",
        headers=headers,
        json={
            "branch": "main",
            "commitSha": "oai002",
            "provider": "openai-compatible",
            "model": "llama3.2",
            "chunking": "regex-512",
            "targetUrl": "http://127.0.0.1:11434/v1",
        },
    )
    assert oai_ssrf.status_code == 422
    assert oai_ssrf.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_openai_compatible_provider_parsing_ssrf_and_local_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "evalgate_allow_local_targets", False)
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(""))
    monkeypatch.setattr(settings, "openai_compatible_api_key", SecretStr(""))

    provider = OpenAICompatibleProvider()

    # Blocked by default when local opt-in is false.
    with pytest.raises(ProviderError, match="SSRF check blocked"):
        await provider.generate(
            case_key="TC-001",
            title="Local test",
            category="citations",
            question="Where is verifyAccessToken?",
            context_hint="src/auth/verify.ts",
            expected_facts=["verifyAccessToken"],
            contract_type="Grounded Prose",
            json_schema=None,
            model="llama3.2",
            chunking="regex-512",
            branch="main",
            commit_sha="loc001",
            target_url="http://127.0.0.1:11434/v1",
        )

    # Allowed in dev when EVALGATE_ALLOW_LOCAL_TARGETS=true; omits Authorization header.
    monkeypatch.setattr(settings, "evalgate_allow_local_targets", True)
    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post("http://127.0.0.1:11434/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": "verifyAccessToken in src/auth/verify.ts"}}
                    ],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 30},
                },
            )
        )
        res = await provider.generate(
            case_key="TC-001",
            title="Local Ollama test",
            category="citations",
            question="Where is verifyAccessToken?",
            context_hint="src/auth/verify.ts",
            expected_facts=["verifyAccessToken"],
            contract_type="Grounded Prose",
            json_schema=None,
            model="llama3.2",
            chunking="regex-512",
            branch="main",
            commit_sha="loc002",
            target_url="http://127.0.0.1:11434/v1",
        )
    assert "verifyAccessToken" in res.output
    assert res.prompt_tokens == 120
    assert res.completion_tokens == 30
    assert res.cost_usd == 0.0
    assert "authorization" not in route.calls[0].request.headers

    # Even with local opt-in true, cloud metadata IPs remain strictly blocked.
    with pytest.raises(SSRFValidationError):
        await prepare_pinned_target(
            "http://169.254.169.254/latest/meta-data/",
            allow_local_targets=True,
        )

    # DNS rebinding: http://localhost resolving to non-loopback public IP is rejected.
    def _evil_dns(host: str, port: int, family: int = 0, type: int = 0) -> list[object]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", _evil_dns)
    with pytest.raises(SSRFValidationError, match="non-loopback"):
        await prepare_pinned_target("http://localhost:11434/v1", allow_local_targets=True)

    # Production environment forcibly disables EVALGATE_ALLOW_LOCAL_TARGETS.
    prod_settings = Settings(
        environment="production",
        cors_allow_origins=["https://evalgate.example.com"],
        evalgate_allow_local_targets=True,
        allow_insecure_target_http=True,
    )
    assert prod_settings.evalgate_allow_local_targets is False
    assert prod_settings.allow_local_targets is False
    assert prod_settings.allow_insecure_target_http is False


async def test_openai_compatible_binds_api_key_strictly_to_configured_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _public_dns(host: str, port: int, family: int = 0, type: int = 0) -> list[object]:
        ip = "127.0.0.1" if host == "127.0.0.1" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", _public_dns)

    settings = get_settings()
    fake_key = "".join(["sk", "-OriginBoundSecretKey1234567890abcd"])
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "evalgate_allow_local_targets", False)
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(fake_key))
    monkeypatch.setattr(settings, "openai_compatible_api_key", SecretStr(""))
    monkeypatch.setattr(settings, "openai_compatible_base_url", "https://gateway.example.com/v1")

    provider = OpenAICompatibleProvider()
    ok_payload = {
        "choices": [{"message": {"content": "ok"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }

    # Matching configured origin (even with uppercase host / explicit :443) receives key.
    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post("https://93.184.216.34/v1/chat/completions").mock(
            return_value=httpx.Response(200, json=ok_payload)
        )
        await provider.generate(
            case_key="TC-001",
            title="Same origin",
            category="citations",
            question="Q",
            context_hint="src/",
            expected_facts=[],
            contract_type="Grounded Prose",
            json_schema=None,
            model="gpt-4o-mini",
            chunking="default",
            branch="main",
            commit_sha="orig01",
            target_url="https://GATEWAY.EXAMPLE.COM:443/v1",
        )
        assert route.calls[0].request.headers.get("authorization") == f"Bearer {fake_key}"

    # Different host MUST receive zero Authorization header.
    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post("https://93.184.216.34/v1/chat/completions").mock(
            return_value=httpx.Response(200, json=ok_payload)
        )
        await provider.generate(
            case_key="TC-002",
            title="Evil host",
            category="citations",
            question="Q",
            context_hint="src/",
            expected_facts=[],
            contract_type="Grounded Prose",
            json_schema=None,
            model="gpt-4o-mini",
            chunking="default",
            branch="main",
            commit_sha="orig02",
            target_url="https://attacker.example.com/v1",
        )
        assert "authorization" not in route.calls[0].request.headers

    # Different port on same host MUST receive zero Authorization header.
    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post("https://93.184.216.34:8443/v1/chat/completions").mock(
            return_value=httpx.Response(200, json=ok_payload)
        )
        await provider.generate(
            case_key="TC-003",
            title="Wrong port",
            category="citations",
            question="Q",
            context_hint="src/",
            expected_facts=[],
            contract_type="Grounded Prose",
            json_schema=None,
            model="gpt-4o-mini",
            chunking="default",
            branch="main",
            commit_sha="orig03",
            target_url="https://gateway.example.com:8443/v1",
        )
        assert "authorization" not in route.calls[0].request.headers

    # Local loopback target MUST receive zero Authorization header even when key is set.
    monkeypatch.setattr(settings, "evalgate_allow_local_targets", True)
    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post("http://127.0.0.1:11434/v1/chat/completions").mock(
            return_value=httpx.Response(200, json=ok_payload)
        )
        await provider.generate(
            case_key="TC-004",
            title="Local Ollama",
            category="citations",
            question="Q",
            context_hint="src/",
            expected_facts=[],
            contract_type="Grounded Prose",
            json_schema=None,
            model="llama3.2",
            chunking="default",
            branch="main",
            commit_sha="orig04",
            target_url="http://127.0.0.1:11434/v1",
        )
        assert "authorization" not in route.calls[0].request.headers
