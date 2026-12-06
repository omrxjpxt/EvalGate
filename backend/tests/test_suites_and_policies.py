from __future__ import annotations

import json

from httpx import AsyncClient


async def test_suites_versions_create_case_and_jsonl_import(
    client: AsyncClient,
    seeded_api_key: str,
) -> None:
    headers = {"Authorization": f"Bearer {seeded_api_key}"}

    ver_resp = await client.get("/api/v1/suites/codebase-ai-core/versions", headers=headers)
    assert ver_resp.status_code == 200
    ver_data = ver_resp.json()
    assert ver_data["suite"]["activeVersion"] == "v2.4"
    assert [(v["version"], v["caseCount"]) for v in ver_data["versions"]] == [
        ("v2.4", 25),
        ("v2.3", 22),
        ("v2.2", 19),
    ]

    cases_resp = await client.get(
        "/api/v1/suites/codebase-ai-core/cases",
        headers=headers,
        params={"version": "v2.4", "category": "json-schema"},
    )
    assert cases_resp.status_code == 200
    assert cases_resp.json()["total"] == 2
    assert cases_resp.json()["items"][0]["id"] == "TC-003"
    assert cases_resp.json()["items"][0]["lastPrStatus"] == "REGRESSED"

    # Single case creation validates JSON Schema Draft 2020-12 and increments TC-026
    create_resp = await client.post(
        "/api/v1/suites/codebase-ai-core/cases",
        headers=headers,
        json={
            "title": "Verify webhook retry jitter",
            "category": "citations",
            "weight": "Critical",
            "question": "Cite retry backoff in src/webhooks/retry.ts",
            "contextHint": "src/webhooks/retry.ts",
            "expectedFacts": ["Uses exponential backoff with jitter"],
            "contractType": "JSON Schema",
            "jsonSchema": json.dumps(
                {
                    "$schema": "https://json-schema.org/draft/2020-12/schema",
                    "type": "object",
                    "required": ["answer"],
                    "properties": {"answer": {"type": "string"}},
                }
            ),
            "rubric": "5: Valid citation JSON.",
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()["item"]
    assert created["id"] == "TC-026"
    assert created["version"] == "v2.4"

    # JSONL atomic validation rejects entire batch on malformed line
    bad_jsonl = '{"title":"Valid line","question":"Q1"}\n{"title":"Missing question"}\n'
    bad_import = await client.post(
        "/api/v1/suites/codebase-ai-core/import",
        headers=headers,
        json={"jsonl": bad_jsonl, "version": "v2.4"},
    )
    assert bad_import.status_code == 422
    assert bad_import.json()["error"]["code"] == "VALIDATION_ERROR"

    # Valid JSONL import adds TC-027 and TC-028 cleanly
    line1 = json.dumps(
        {
            "title": "Health probe threshold",
            "category": "rag-grounding",
            "weight": "Standard",
            "question": "What does GET /health return if Redis exceeds 200ms?",
            "expectedFacts": ["Returns HTTP 503"],
            "contractType": "Grounded Prose",
        }
    )
    line2 = json.dumps(
        {
            "title": "Rate limit header citation",
            "category": "json-schema",
            "weight": "Critical",
            "question": "Cite attachRateLimitHeaders",
            "contractType": "JSON Schema",
        }
    )
    good_jsonl = f"{line1}\n{line2}\n"
    good_import = await client.post(
        "/api/v1/suites/codebase-ai-core/import",
        headers=headers,
        json={"jsonl": good_jsonl, "version": "v2.4"},
    )
    assert good_import.status_code == 201
    imp_data = good_import.json()
    assert imp_data["importedCount"] == 2
    assert [item["id"] for item in imp_data["items"]] == ["TC-027", "TC-028"]


async def test_policies_get_and_put_and_project_meta(
    client: AsyncClient,
    seeded_api_key: str,
) -> None:
    headers = {"Authorization": f"Bearer {seeded_api_key}"}

    get_resp = await client.get("/api/v1/policies", headers=headers)
    assert get_resp.status_code == 200
    policy = get_resp.json()
    assert policy == {
        "minPassRatePct": 95.0,
        "maxPassDropPct": 2.0,
        "minAvgJudgeScore": 4.0,
        "blockOnCriticalRegression": True,
        "p95LatencyCeilingMs": 1000,
        "maxCostIncreasePct": 15.0,
        "strictJsonSchema": True,
        "requireGroundedCitations": True,
        "protectedBranch": "main",
        "statusCheckContext": "evalgate / codebase-ai-core",
        "triggerEvents": "pull_request (opened, synchronize, reopened)",
    }

    updated_payload = {**policy, "minPassRatePct": 92.5, "p95LatencyCeilingMs": 1200}
    put_resp = await client.put("/api/v1/policies", headers=headers, json=updated_payload)
    assert put_resp.status_code == 200
    assert put_resp.json()["minPassRatePct"] == 92.5
    assert put_resp.json()["p95LatencyCeilingMs"] == 1200

    meta_resp = await client.get("/api/v1/projects/acme%2Fcodebase-ai", headers=headers)
    assert meta_resp.status_code == 200
    meta = meta_resp.json()
    assert meta["fullName"] == "acme/codebase-ai"
    assert meta["baselineSha"] == "a81c4f2"


async def test_suites_import_caps_and_field_bounds(
    client: AsyncClient,
    seeded_api_key: str,
) -> None:
    headers = {"Authorization": f"Bearer {seeded_api_key}"}

    # Oversized contextHint (> 255 DB column length) is rejected cleanly as 422 instead of 500
    long_ctx_resp = await client.post(
        "/api/v1/suites/codebase-ai-core/cases",
        headers=headers,
        json={
            "title": "Long context check",
            "category": "citations",
            "question": "Check length bounds",
            "contextHint": "src/" + ("a" * 300),
            "contractType": "Grounded Prose",
        },
    )
    assert long_ctx_resp.status_code == 422

    # > 1 MiB JSONL import is rejected with 413 PAYLOAD_TOO_LARGE
    huge_body = "x" * 1_100_000
    too_big = await client.post(
        "/api/v1/suites/codebase-ai-core/import",
        headers={**headers, "Content-Type": "text/plain"},
        content=huge_body,
    )
    assert too_big.status_code == 413
    assert too_big.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

    # > 500 JSONL lines is rejected with 422 VALIDATION_ERROR
    many_lines = "\n".join(json.dumps({"title": f"Case {i}", "question": "Q"}) for i in range(501))
    too_many = await client.post(
        "/api/v1/suites/codebase-ai-core/import",
        headers=headers,
        json={"jsonl": many_lines, "version": "v2.4"},
    )
    assert too_many.status_code == 422
    assert too_many.json()["error"]["code"] == "VALIDATION_ERROR"
