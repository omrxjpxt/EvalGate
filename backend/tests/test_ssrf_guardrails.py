from __future__ import annotations

import socket

import httpx
import pytest
import respx
from httpx import AsyncClient

from app.core.ssrf import SSRFValidationError, is_blocked_ip, prepare_pinned_target
from app.providers.base import ProviderError, RetryableProviderError
from app.providers.http_endpoint import MAX_RESPONSE_BYTES, HttpEndpointProvider


@pytest.mark.parametrize(
    ("url", "allow_http"),
    [
        ("http://127.0.0.1:8000/eval", True),
        ("https://localhost/eval", False),
        ("http://[::1]/eval", True),
        ("http://169.254.169.254/latest/meta-data/", True),
        ("https://[fd00:ec2::254]/latest/meta-data/", False),
        ("http://[fec0::1]/eval", True),
        ("https://10.0.0.5/internal", False),
        ("https://172.16.1.2/internal", False),
        ("https://192.168.1.10/internal", False),
        ("https://100.64.0.10/cgnat", False),
        ("http://[::ffff:169.254.169.254]/", True),
        ("https://user:pass@public.example.com/eval", False),
        ("http://public.example.com/eval", False),
        ("https://public.example.com/eval\r\nHost:evil", False),
    ],
)
async def test_ssrf_blocks_private_loopback_metadata_and_bad_schemes(
    url: str,
    allow_http: bool,
) -> None:
    with pytest.raises(SSRFValidationError):
        await prepare_pinned_target(url, allow_insecure_http=allow_http)


def test_is_blocked_ip_unwraps_ipv4_mapped_ipv6() -> None:
    assert is_blocked_ip("::ffff:127.0.0.1") is True
    assert is_blocked_ip("::ffff:169.254.169.254") is True
    assert is_blocked_ip("fec0::1") is True
    assert is_blocked_ip("fd00:ec2::254") is True
    assert is_blocked_ip("93.184.216.34") is False


async def test_dns_rebinding_pinning_and_mixed_dns_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Reject hostname if any DNS A record resolves to internal metadata IP
    def _mixed_dns(host: str, port: int, family: int = 0, type: int = 0) -> list[object]:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", _mixed_dns)
    with pytest.raises(SSRFValidationError):
        await prepare_pinned_target("https://rebind.example.com/eval")

    # Public DNS resolves once and pins connect URL to validated IP while keeping Host/SNI
    def _public_dns(host: str, port: int, family: int = 0, type: int = 0) -> list[object]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", _public_dns)
    pinned = await prepare_pinned_target("https://staging.example.com/api/query")
    assert pinned.pinned_ip == "93.184.216.34"
    assert pinned.pinned_connect_url == "https://93.184.216.34/api/query"
    assert pinned.host_header == "staging.example.com"
    assert pinned.hostname == "staging.example.com"


async def test_http_endpoint_provider_blocks_redirects_and_redacts_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _public_dns(host: str, port: int, family: int = 0, type: int = 0) -> list[object]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", _public_dns)

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://93.184.216.34/api/query").mock(
            return_value=httpx.Response(
                302,
                headers={"Location": "http://169.254.169.254/latest/meta-data/"},
            )
        )
        provider = HttpEndpointProvider()
        with pytest.raises(ProviderError, match="disallowed redirect"):
            await provider.generate(
                case_key="TC-001",
                title="Test",
                category="rag-grounding",
                question="Q",
                context_hint="src/",
                expected_facts=[],
                contract_type="Grounded Prose",
                json_schema=None,
                model="http-target",
                chunking="custom",
                branch="pr-1",
                commit_sha="abc",
                target_url="https://staging.example.com/api/query",
            )

    fake_openai_key = "".join(["sk", "-VerySecretOpenAIKey1234567890abcd"])
    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://93.184.216.34/api/query").mock(
            return_value=httpx.Response(
                200,
                json={"output": f"leaked {fake_openai_key} in response"},
            )
        )
        provider = HttpEndpointProvider()
        res = await provider.generate(
            case_key="TC-001",
            title="Test",
            category="rag-grounding",
            question="Q",
            context_hint="src/",
            expected_facts=[],
            contract_type="Grounded Prose",
            json_schema=None,
            model="http-target",
            chunking="custom",
            branch="pr-1",
            commit_sha="abc",
            target_url="https://staging.example.com/api/query",
        )
        assert "VerySecret" not in res.output
        assert "[REDACTED]" in res.output


async def test_http_endpoint_provider_caps_response_and_error_body_sizes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _public_dns(host: str, port: int, family: int = 0, type: int = 0) -> list[object]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", _public_dns)
    provider = HttpEndpointProvider()

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://93.184.216.34/api/query").mock(
            return_value=httpx.Response(200, content=b"x" * (MAX_RESPONSE_BYTES + 128))
        )
        with pytest.raises(ProviderError, match="bytes cap"):
            await provider.generate(
                case_key="TC-001",
                title="Test",
                category="rag-grounding",
                question="Q",
                context_hint="src/",
                expected_facts=[],
                contract_type="Grounded Prose",
                json_schema=None,
                model="http-target",
                chunking="custom",
                branch="pr-1",
                commit_sha="abc",
                target_url="https://staging.example.com/api/query",
            )

    secret_token = "".join(["sk", "-BoundedErrorToken1234567890abcd"])
    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://93.184.216.34/api/query").mock(
            return_value=httpx.Response(500, content=(f"{secret_token} " + ("z" * 20_000)).encode())
        )
        with pytest.raises(RetryableProviderError) as exc_err:
            await provider.generate(
                case_key="TC-001",
                title="Test",
                category="rag-grounding",
                question="Q",
                context_hint="src/",
                expected_facts=[],
                contract_type="Grounded Prose",
                json_schema=None,
                model="http-target",
                chunking="custom",
                branch="pr-1",
                commit_sha="abc",
                target_url="https://staging.example.com/api/query",
            )
        assert "BoundedErrorToken" not in str(exc_err.value)
        assert len(str(exc_err.value)) < 300


async def test_post_runs_rejects_ssrf_target_url(
    client: AsyncClient,
    seeded_api_key: str,
) -> None:
    resp = await client.post(
        "/api/v1/runs",
        headers={"Authorization": f"Bearer {seeded_api_key}"},
        json={
            "branch": "feat/ssrf-test",
            "commitSha": "dead123",
            "provider": "http-endpoint",
            "model": "http-target",
            "chunking": "custom",
            "targetUrl": "http://169.254.169.254/latest/meta-data/",
        },
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"

    non_http_resp = await client.post(
        "/api/v1/runs",
        headers={"Authorization": f"Bearer {seeded_api_key}"},
        json={
            "branch": "feat/ssrf-test",
            "commitSha": "dead124",
            "provider": "mock-deterministic",
            "model": "mock-deterministic",
            "chunking": "regex-512",
            "targetUrl": "http://169.254.169.254/latest/meta-data/",
        },
    )
    assert non_http_resp.status_code == 422
    assert non_http_resp.json()["error"]["code"] == "VALIDATION_ERROR"
