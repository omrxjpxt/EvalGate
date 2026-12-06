from __future__ import annotations

import json
import time

from app.db.seed_data import (
    CITATION_SCHEMA_V2,
    PR_42_DETAILED_CASES,
    REFACTOR_PLAN_SCHEMA,
    SECURITY_AUDIT_SCHEMA,
)
from app.services.graders import check_grounded_citations, grade_case, grade_json_schema


def test_json_schema_validator_handles_valid_errors_and_root_fallbacks() -> None:
    # 1. Valid CitationPayload.v2
    valid_payload = str(PR_42_DETAILED_CASES["TC-003"]["baseline"]["output"])
    ok, errors, parsed = grade_json_schema(
        valid_payload, CITATION_SCHEMA_V2, strict_json_schema=True
    )
    assert ok is True
    assert errors == []
    assert parsed is not None

    # 2. Markdown-wrapped JSON rejected under strictJsonSchema=True with root "$" fallback
    fenced = f"```json\n{valid_payload}\n```"
    ok_fence, err_fence, _ = grade_json_schema(fenced, CITATION_SCHEMA_V2, strict_json_schema=True)
    assert ok_fence is False
    assert err_fence[0]["path"] == "$"
    assert "no markdown fences" in err_fence[0]["expected"]

    # Non-strict mode unwraps markdown fences cleanly
    ok_loose, err_loose, _ = grade_json_schema(fenced, CITATION_SCHEMA_V2, strict_json_schema=False)
    assert ok_loose is True
    assert err_loose == []

    # 3. Malformed JSON emits root "$" fallback without unhandled exception
    fake_bearer = "".join(["Bear", "er ", "sk", "-SecretToken1234567890123456"])
    ok_bad, err_bad, _ = grade_json_schema(
        f"not json at all {fake_bearer}",
        CITATION_SCHEMA_V2,
        strict_json_schema=True,
    )
    assert ok_bad is False
    assert err_bad[0]["path"] == "$"
    assert "SecretToken" not in err_bad[0]["actual"]

    # 4. Property-level SchemaValidationError on TC-003 & TC-004 regressions
    bad_tc3 = str(PR_42_DETAILED_CASES["TC-003"]["candidate"]["output"])
    ok3, errs3, _ = grade_json_schema(bad_tc3, CITATION_SCHEMA_V2, strict_json_schema=True)
    assert ok3 is False
    paths3 = {e["path"] for e in errs3}
    assert "$.citations[0].line_range" in paths3
    assert "$.citations[0].symbol_kind" in paths3

    bad_tc4 = str(PR_42_DETAILED_CASES["TC-004"]["candidate"]["output"])
    ok4, errs4, _ = grade_json_schema(bad_tc4, REFACTOR_PLAN_SCHEMA, strict_json_schema=True)
    assert ok4 is False
    assert any(e["path"] == "$.affected_files" for e in errs4)

    sec_ok, sec_errs, _ = grade_json_schema(
        json.dumps(
            {
                "vulnerable": False,
                "cwe": "N/A",
                "evidence_file": "src/db/repos.ts",
                "remediation": "Uses positional parameters.",
            }
        ),
        SECURITY_AUDIT_SCHEMA,
        strict_json_schema=True,
    )
    assert sec_ok is True
    assert sec_errs == []


def test_grounded_citation_checker_catches_hallucinations() -> None:
    base_out = str(PR_42_DETAILED_CASES["TC-005"]["baseline"]["output"])
    cand_out = str(PR_42_DETAILED_CASES["TC-005"]["candidate"]["output"])
    hint = "src/api/router.ts · src/cache/ratelimit.ts"
    facts = [
        "Cites src/api/router.ts as registration point",
        "Notes fail-open fallback logs warn metric rate_limit_degraded",
    ]

    ok_base, cov_base = check_grounded_citations(base_out, hint, facts)
    assert ok_base is True
    assert cov_base >= 0.5

    ok_cand, _cov_cand = check_grounded_citations(cand_out, hint, facts)
    assert ok_cand is False


async def test_grade_case_end_to_end_and_redaction() -> None:
    fake_google_key = "".join(["AI", "zaSyDummySecretValue1234567890abcd"])
    outcome = await grade_case(
        case_key="TC-001",
        question="Verify JWT handling",
        context_hint="src/auth/verify.ts · src/auth/errors.ts",
        expected_facts=["References verifyAccessToken", "Returns TokenExpiredError"],
        contract_type="JSON Schema",
        json_schema=CITATION_SCHEMA_V2,
        rubric="5: Valid citation",
        output=json.dumps(
            {
                "answer": (
                    f"verifyAccessToken returns TokenExpiredError; "
                    f"token {fake_google_key} scrubbed."
                ),
                "confidence": 0.95,
                "citations": [
                    {
                        "file_path": "src/auth/verify.ts",
                        "symbol_kind": "function",
                        "line_range": [14, 44],
                    }
                ],
            }
        ),
        provider_name="mock-deterministic",
        strict_json_schema=True,
        require_grounded_citations=True,
    )
    assert outcome.verdict == "PASS"
    assert outcome.schema_valid is True
    assert outcome.citation_grounded is True
    assert outcome.judge_score >= 4.0
    assert fake_google_key[:8] not in outcome.output
    assert "[REDACTED]" in outcome.output


def test_grade_json_schema_no_redos_on_unclosed_markdown_fence() -> None:
    malicious = "```json\n" + (" " * 30_000) + "x"
    start = time.monotonic()
    ok, errors, _ = grade_json_schema(malicious, CITATION_SCHEMA_V2, strict_json_schema=True)
    elapsed = time.monotonic() - start
    assert elapsed < 0.5
    assert ok is False
    assert errors[0]["path"] == "$"
