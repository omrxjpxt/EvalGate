from __future__ import annotations

import importlib.util
import os
import socket
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_GATE_SCRIPT_PATH = Path(__file__).resolve().parents[2] / ".github" / "scripts" / "evalgate_gate.py"


def _load_gate_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("evalgate_gate_cli", _GATE_SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["evalgate_gate_cli"] = module
    spec.loader.exec_module(module)
    return module


def test_validate_project_slug_accepts_valid_and_rejects_bad() -> None:
    gate = _load_gate_module()
    assert gate._validate_project_slug("") is None
    assert gate._validate_project_slug("   ") is None
    assert gate._validate_project_slug("acme/codebase-ai") == "acme/codebase-ai"
    assert gate._validate_project_slug("org_1/repo.v2-beta") == "org_1/repo.v2-beta"

    for bad in (
        "Acme/Repo",
        "acme/../secret",
        "only-one-segment",
        "acme/repo/extra",
        "acme/repo?x=1",
        "a" * 70 + "/repo",
    ):
        with pytest.raises(ValueError):
            gate._validate_project_slug(bad)


def test_github_actions_forces_strict_ssrf_lockouts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = _load_gate_module()
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("EVALGATE_CLI_ALLOW_LOCALHOST", "true")
    monkeypatch.setenv("ALLOW_INSECURE_TARGET_HTTP", "true")
    monkeypatch.setenv("EVALGATE_API_URL", "http://127.0.0.1:8000")
    monkeypatch.setenv("EVALGATE_API_KEY", "eg_live_test_synthetic_token_0001")

    assert gate.main() == 1

    # Also verify insecure HTTP TARGET_URL is blocked when GITHUB_ACTIONS=true.
    monkeypatch.setenv("EVALGATE_API_URL", "https://93.184.216.34")
    monkeypatch.setenv("TARGET_URL", "http://93.184.216.34/eval")
    assert gate.main() == 1


def test_validate_url_fails_closed_on_dns_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = _load_gate_module()

    def _boom(*_args: Any, **_kwargs: Any) -> list[Any]:
        raise socket.gaierror("temporary dns failure")

    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    with pytest.raises(gate.UrlValidationError, match="DNS lookup failed"):
        gate._validate_url(
            "https://unresolvable.invalid",
            name="EVALGATE_API_URL",
            allow_http=False,
            allow_private_and_loopback=False,
        )


def test_redact_secrets_scrubs_all_patterns() -> None:
    gate = _load_gate_module()
    bearer_tok = "tok_" + "A" * 20
    google_tok = "AIza" + "B" * 35
    openai_tok = "sk-" + "C" * 30
    gh_tok = "ghp_" + "D" * 24
    gh_pat = "github_pat_" + "E" * 24
    eg_tok = "eg_live_" + "F" * 16
    custom_tok = "super_secret_custom_99999"
    pem_block = "-----BEGIN PRIVATE KEY-----\nabc123\n-----END PRIVATE KEY-----"

    raw = (
        f"Authorization: Bearer {bearer_tok} "
        f"x-api-key: {custom_tok} "
        f"x-goog-api-key={google_tok} "
        f"url=https://api.example.com/v1?api_key={openai_tok}&access_token={gh_tok} "
        f"pat={gh_pat} eg={eg_tok} "
        f"pg=postgresql+asyncpg://app:pw123@db:5432/evalgate "
        f"redis=redis://:redispass@cache:6379/0 "
        f"{pem_block}"
    )
    redacted = gate._redact_secrets(raw, extra_secrets=(custom_tok,))
    for secret in (
        bearer_tok,
        google_tok,
        openai_tok,
        gh_tok,
        gh_pat,
        eg_tok,
        custom_tok,
        "pw123",
        "redispass",
        "abc123",
    ):
        assert secret not in redacted


@pytest.mark.parametrize(
    ("verdict", "expected_exit"),
    [("PASS", 0), ("CANCELLED", 0), ("FAIL", 1)],
)
def test_project_slug_header_and_terminal_exit_codes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    verdict: str,
    expected_exit: int,
) -> None:
    gate = _load_gate_module()
    summary_file = tmp_path / "summary.md"
    calls: list[dict[str, Any]] = []

    class _FakeResp:
        def __init__(self, body: bytes, status: int = 200) -> None:
            self._body = body
            self.status = status

        def read(self, _n: int = -1) -> bytes:
            return self._body

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

    def _fake_open(req: Any, timeout: float = 15.0) -> _FakeResp:
        calls.append(
            {
                "url": req.full_url,
                "method": req.get_method(),
                "project": req.get_header("X-evalgate-project"),
                "timeout": timeout,
            }
        )
        if req.get_method() == "POST":
            return _FakeResp(b'{"run": {"id": "run-cli-test-1"}}', status=202)
        payload = (
            '{"run": {"id": "run-cli-test-1", "verdict": "'
            + verdict
            + '", "passRate": 100.0, "p95LatencyMs": 420, "costUsd": 0.0012, '
            '"schemaErrors": 0, "providerErrorCount": 0, "provider": "mock-deterministic", '
            '"suiteVersion": "v2.4", "ruleViolations": []}}'
        ).encode()
        return _FakeResp(payload, status=200)

    monkeypatch.setattr(gate._HTTP_OPENER, "open", _fake_open)
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    monkeypatch.setenv("EVALGATE_CLI_ALLOW_LOCALHOST", "true")
    monkeypatch.setenv("EVALGATE_API_URL", "http://127.0.0.1:8000")
    monkeypatch.setenv("FRONTEND_BASE_URL", "http://127.0.0.1:3000")
    monkeypatch.setenv("EVALGATE_API_KEY", "eg_live_test_synthetic_token_0002")
    monkeypatch.setenv("EVALGATE_PROJECT_SLUG", "omrxjpxt/evalgate-live-gemini")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))

    rc = gate.main()
    assert rc == expected_exit
    assert len(calls) == 2
    assert calls[0]["method"] == "POST"
    assert calls[1]["method"] == "GET"
    assert calls[0]["project"] == "omrxjpxt/evalgate-live-gemini"
    assert calls[1]["project"] == "omrxjpxt/evalgate-live-gemini"
    assert summary_file.exists()
    content = summary_file.read_text(encoding="utf-8")
    assert verdict in content
    assert "MOCK" in content


def test_write_step_summary_caps_oversized_markdown(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gate = _load_gate_module()
    summary_file = tmp_path / "big-summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))

    oversized = "x" * (gate.MAX_SUMMARY_BYTES + 20_000)
    gate._write_step_summary(oversized)
    data = summary_file.read_bytes()
    assert len(data) <= gate.MAX_SUMMARY_BYTES
    assert b"...(truncated)" in data
    assert os.path.getsize(summary_file) == len(data)
