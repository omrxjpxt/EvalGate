#!/usr/bin/env python3
"""Zero-dependency EvalGate CI trigger and terminal verdict gate."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _http_json(
    url: str,
    *,
    api_key: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 15.0,
) -> tuple[int, dict[str, Any]]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return err.code, parsed


def _write_step_summary(markdown: str) -> None:
    summary_path = _env("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write(markdown + "\n")


def main() -> int:
    api_url = _env("EVALGATE_API_URL").rstrip("/")
    api_key = _env("EVALGATE_API_KEY")
    frontend_url = _env("FRONTEND_BASE_URL", "http://localhost:3000").rstrip("/")

    if not api_url:
        print("Error: EVALGATE_API_URL environment variable is required.", file=sys.stderr)
        return 1
    if not api_key:
        print("Error: EVALGATE_API_KEY secret is required.", file=sys.stderr)
        return 1

    raw_pr = _env("PR_NUMBER")
    pr_number = int(raw_pr) if raw_pr.isdigit() else None
    branch = _env("BRANCH", "main")
    commit_sha = _env("COMMIT_SHA", "head")
    provider = _env("PROVIDER") or None
    model = _env("MODEL", "gemini-2.0-flash")
    chunking = _env("CHUNKING", "ast-treesitter")
    suite_name = _env("SUITE_NAME", "codebase-ai-core")
    author = _env("AUTHOR", "github-actions")
    title = _env("TITLE") or (
        f"PR #{pr_number}: {branch}" if pr_number is not None else f"{branch} CI eval"
    )
    target_url = _env("TARGET_URL") or None

    poll_interval = max(1.0, float(_env("POLL_INTERVAL_SEC", "2")))
    timeout_sec = max(10.0, float(_env("TIMEOUT_SEC", "600")))

    trigger_payload: dict[str, Any] = {
        "branch": branch,
        "commitSha": commit_sha[:40],
        "prNumber": pr_number,
        "title": title[:255],
        "author": author[:120],
        "suiteName": suite_name,
        "model": model,
        "chunking": chunking,
    }
    if provider is not None:
        trigger_payload["provider"] = provider
    if target_url is not None:
        trigger_payload["targetUrl"] = target_url

    status, resp = _http_json(
        f"{api_url}/api/v1/runs",
        api_key=api_key,
        method="POST",
        payload=trigger_payload,
    )
    if status not in (200, 201, 202):
        print(f"Failed to trigger EvalGate run (HTTP {status}): {resp}", file=sys.stderr)
        return 1

    run = resp.get("run", {})
    run_id = str(run.get("id", ""))
    if not run_id:
        print(f"Malformed POST /api/v1/runs response: {resp}", file=sys.stderr)
        return 1

    diff_url = f"{frontend_url}/runs/{urllib.parse.quote(run_id)}"
    print(f"EvalGate run triggered: {run_id}")
    print(f"Inspect live diff: {diff_url}")

    deadline = time.monotonic() + timeout_sec
    transient_failures = 0
    detail_url = f"{api_url}/api/v1/runs/{urllib.parse.quote(run_id)}"

    while time.monotonic() < deadline:
        try:
            get_status, detail = _http_json(detail_url, api_key=api_key, method="GET")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            transient_failures += 1
            if transient_failures > 5:
                print(f"Polling aborted after network errors: {exc}", file=sys.stderr)
                return 1
            time.sleep(poll_interval)
            continue

        if get_status >= 500:
            transient_failures += 1
            if transient_failures > 5:
                print(
                    f"Polling aborted after repeated HTTP {get_status} errors.",
                    file=sys.stderr,
                )
                return 1
            time.sleep(poll_interval)
            continue

        if get_status != 200:
            print(f"Unexpected HTTP {get_status} polling run {run_id}: {detail}", file=sys.stderr)
            return 1

        transient_failures = 0
        current = detail.get("run", {})
        verdict = str(current.get("verdict", "RUNNING"))

        if verdict == "RUNNING":
            print(f"  Status: {current.get('completedAt', 'RUNNING')}")
            time.sleep(poll_interval)
            continue

        pass_rate = current.get("passRate", 0.0)
        p95 = current.get("p95LatencyMs", 0)
        cost_usd = current.get("costUsd", 0.0)
        schema_errors = current.get("schemaErrors", 0)
        violations = current.get("ruleViolations", [])

        print(f"\nEvalGate Terminal Verdict: {verdict}")
        print(
            f"Pass rate: {pass_rate}% | p95: {p95}ms | Cost: ${cost_usd:.4f} | Schema errors: {schema_errors}"
        )
        print(f"Diff link: {diff_url}")
        if violations:
            print("Violations:")
            for item in violations:
                print(f"  - {item}")

        summary_lines = [
            f"### EvalGate Gate Verdict: `{verdict}`",
            "",
            f"- **Suite:** `{suite_name}` (`{current.get('suiteVersion', '')}`)",
            f"- **Model / Chunking:** `{model}` · `{chunking}`",
            f"- **Pass Rate:** `{pass_rate}%` | **p95 Latency:** `{p95}ms` | **Cost:** `${cost_usd:.4f}` | **Schema Errors:** `{schema_errors}`",
            f"- **Dashboard Diff:** [{run_id}]({diff_url})",
        ]
        if violations:
            summary_lines.extend(["", "**Rule Violations:**"])
            summary_lines.extend(f"- {v}" for v in violations)
        _write_step_summary("\n".join(summary_lines))

        if verdict == "PASS":
            return 0
        if verdict == "CANCELLED":
            print("Run superseded by a newer commit; skipping merge block.")
            return 0
        return 1

    print(f"EvalGate run {run_id} timed out after {int(timeout_sec)}s. Diff: {diff_url}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
