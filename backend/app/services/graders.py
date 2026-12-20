from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any, Literal

import httpx
import jsonschema

from app.core.config import get_settings
from app.core.redaction import redact_secrets
from app.providers.gemini import (
    _SAFE_GEMINI_MODEL_RE,
    DEFAULT_GEMINI_MODEL,
    extract_gemini_text,
    parse_retry_after_seconds,
)

_REPO_PATH_RE = re.compile(
    r"\b(?:src|migrations|tests|app)/[A-Za-z0-9_\-/]+(?:\.[A-Za-z0-9_\-]+)*\.[A-Za-z]{1,5}\b"
)
_MISSING_PROP_RE = re.compile(r"'([^']+)' is a required property")
_EXTRA_PROP_RE = re.compile(r"\('([^']+)' was unexpected\)")


def _extract_markdown_fence(trimmed: str) -> str | None:
    """Extract content inside outer ``` or ```json fence in O(n) without regex backtracking."""
    if not trimmed.startswith("```") or not trimmed.endswith("```") or len(trimmed) < 6:
        return None
    inner = trimmed[3:-3]
    if inner.startswith("json"):
        inner = inner[4:]
    return inner.strip()


@dataclass(frozen=True)
class CaseGradingOutcome:
    verdict: Literal["PASS", "FAIL"]
    judge_score: float
    judge_rationale: str
    schema_valid: bool
    schema_errors: list[dict[str, str]]
    citation_grounded: bool
    output: str
    judge_source: Literal["llm", "heuristic"] = "heuristic"


def _json_path_str(path_parts: list[Any], missing_key: str | None = None) -> str:
    out = "$"
    for part in path_parts:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}"
    if missing_key:
        out += f".{missing_key}"
    return out


def _describe_expected(err: jsonschema.ValidationError) -> str:
    if err.validator == "required":
        match = _MISSING_PROP_RE.search(err.message)
        if match:
            return f"required property '{match.group(1)}'"
    if err.validator == "enum" and isinstance(err.validator_value, list):
        return " | ".join(json.dumps(v) for v in err.validator_value)
    if err.validator in ("prefixItems", "minItems", "maxItems") or (
        isinstance(err.validator_value, dict) and "prefixItems" in err.schema
    ):
        return "array[integer, integer]"
    if isinstance(err.schema, dict) and err.schema.get("type") == "array":
        items = err.schema.get("items")
        if isinstance(items, dict) and "type" in items:
            suffix = f" (minItems: {err.schema['minItems']})" if "minItems" in err.schema else ""
            return f"array[{items['type']}]{suffix}"
    if err.validator == "type":
        return str(err.validator_value)
    return str(err.validator_value)[:80]


def _describe_actual(err: jsonschema.ValidationError) -> str:
    if err.validator == "required":
        return "undefined"
    if err.instance is None:
        return "null"
    rendered = json.dumps(err.instance)
    if len(rendered) > 48:
        rendered = f"{rendered[:45]}..."
    return f"{type(err.instance).__name__} ({rendered})"


def grade_json_schema(
    output: str,
    schema: dict[str, Any] | None,
    *,
    strict_json_schema: bool,
) -> tuple[bool, list[dict[str, str]], dict[str, Any] | None]:
    """Stage 1 deterministic Draft 2020-12 JSON Schema grader with $ root fallback."""
    if schema is None:
        try:
            loaded = json.loads(output)
            return True, [], loaded if isinstance(loaded, dict) else None
        except json.JSONDecodeError:
            return True, [], None

    trimmed = output.strip()
    unwrapped = _extract_markdown_fence(trimmed)
    if unwrapped is not None:
        if strict_json_schema:
            return (
                False,
                [
                    {
                        "path": "$",
                        "expected": "valid JSON object (no markdown fences)",
                        "actual": redact_secrets(trimmed[:80]),
                        "message": "Response must not be wrapped in markdown code fences",
                    }
                ],
                None,
            )
        trimmed = unwrapped

    try:
        parsed = json.loads(trimmed)
    except json.JSONDecodeError as exc:
        return (
            False,
            [
                {
                    "path": "$",
                    "expected": "valid JSON object (no markdown fences)",
                    "actual": redact_secrets(trimmed[:80]) or "<empty>",
                    "message": f"Malformed JSON output: {exc.msg}",
                }
            ],
            None,
        )

    if not isinstance(parsed, dict):
        return (
            False,
            [
                {
                    "path": "$",
                    "expected": "object",
                    "actual": type(parsed).__name__,
                    "message": "Top-level JSON value must be an object",
                }
            ],
            None,
        )

    validator = jsonschema.Draft202012Validator(schema)
    raw_errors = sorted(validator.iter_errors(parsed), key=lambda e: list(e.absolute_path))
    if not raw_errors:
        return True, [], parsed

    formatted: list[dict[str, str]] = []
    for err in raw_errors:
        missing_key: str | None = None
        if err.validator == "required":
            req_match = _MISSING_PROP_RE.search(err.message)
            if req_match:
                missing_key = req_match.group(1)
        elif err.validator == "additionalProperties":
            extra_match = _EXTRA_PROP_RE.search(err.message)
            if extra_match:
                missing_key = extra_match.group(1)

        path_str = _json_path_str(list(err.absolute_path), missing_key=missing_key)
        formatted.append(
            {
                "path": path_str,
                "expected": _describe_expected(err),
                "actual": _describe_actual(err),
                "message": err.message,
            }
        )

    return False, formatted, parsed


def check_grounded_citations(
    output: str,
    context_hint: str,
    expected_facts: list[str],
) -> tuple[bool, float]:
    """Verify repository path citations match known hints/facts and score assertion coverage."""
    reference_corpus = f"{context_hint} {' '.join(expected_facts)}".lower()
    hinted_paths = {p.lower() for p in _REPO_PATH_RE.findall(reference_corpus)}
    cited_paths = {p.lower() for p in _REPO_PATH_RE.findall(output)}

    # If context_hint specifies concrete repository files and output cites an unknown file,
    # mark ungrounded (catches hallucinated middleware/file paths such as TC-005).
    if hinted_paths and cited_paths:
        unknown_paths = cited_paths - hinted_paths
        if unknown_paths:
            return False, 0.0

    # Contradiction guard for fail-open vs fail-closed behavior checks.
    lower_out = output.lower()
    if "fail-open" in reference_corpus and (
        "fails closed" in lower_out or "fail closed" in lower_out
    ):
        return False, 0.1

    if not expected_facts:
        return True, 1.0

    # Assertion anchor coverage heuristic using code symbols, numbers, and salient tokens.
    matched = 0
    for fact in expected_facts:
        tokens = [
            tok.lower()
            for tok in re.findall(r"[A-Za-z0-9_./\-:<=>]{3,}", fact)
            if tok.lower()
            not in {"the", "and", "with", "that", "from", "into", "uses", "notes", "confirms"}
        ]
        if not tokens:
            matched += 1
            continue
        hits = sum(1 for tok in tokens if tok in lower_out)
        if hits >= max(1, min(2, len(tokens) // 2)):
            matched += 1

    coverage = matched / len(expected_facts)
    grounded = bool(cited_paths & hinted_paths) if hinted_paths and cited_paths else coverage >= 0.4
    return grounded, coverage


def _parse_judge_json(raw_text: str) -> dict[str, Any] | None:
    """Parse judge JSON directly, after unwrapping markdown fences, or from outer braces."""
    trimmed = raw_text.strip()
    if not trimmed:
        return None
    candidates: list[str] = [trimmed]
    unwrapped = _extract_markdown_fence(trimmed)
    if unwrapped is not None:
        candidates.insert(0, unwrapped)
    first_brace = trimmed.find("{")
    last_brace = trimmed.rfind("}")
    if 0 <= first_brace < last_brace:
        candidates.append(trimmed[first_brace : last_brace + 1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict) and "score" in parsed:
                return parsed
        except json.JSONDecodeError:
            continue
    return None


async def _live_judge_score(
    *,
    question: str,
    expected_facts: list[str],
    rubric: str,
    output: str,
    client: httpx.AsyncClient | None = None,
) -> tuple[float, str] | None:
    """Optional live Gemini judge call; returns None cleanly if unconfigured or unavailable."""
    settings = get_settings()
    api_key = settings.gemini_api_key.get_secret_value().strip()
    if not api_key:
        return None

    judge_model = settings.evalgate_judge_model.strip() or DEFAULT_GEMINI_MODEL
    if not _SAFE_GEMINI_MODEL_RE.match(judge_model) or ".." in judge_model:
        return None

    prompt = (
        "Grade the candidate answer from 1.0 to 5.0 against the rubric and expected facts.\n"
        "Return strict JSON with no markdown fences: "
        '{"score": 4.5, "rationale": "one short sentence"}\n'
        f"Question: {question}\n"
        f"Expected facts: {json.dumps(expected_facts)}\n"
        f"Rubric: {rubric}\n"
        f"Candidate output:\n{output[:3000]}"
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{judge_model}:generateContent"
    owns_client = client is None
    http_client = client or httpx.AsyncClient(
        timeout=httpx.Timeout(20.0, connect=5.0),
        follow_redirects=False,
    )
    try:
        resp: httpx.Response | None = None
        for attempt in range(2):
            resp = await http_client.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "temperature": 0.0,
                        "responseMimeType": "application/json",
                    },
                },
                follow_redirects=False,
            )
            if resp.status_code == 429 and attempt == 0:
                delay = parse_retry_after_seconds(resp.headers.get("Retry-After"), cap_sec=15.0)
                await asyncio.sleep(delay if delay is not None else 1.5)
                continue
            break
        if resp is None or resp.status_code != 200:
            return None
        data = resp.json()
        if not isinstance(data, dict):
            return None
        text = extract_gemini_text(data)
        parsed = _parse_judge_json(text)
        if parsed is None:
            return None
        score = min(5.0, max(1.0, round(float(parsed["score"]), 2)))
        rationale = redact_secrets(str(parsed.get("rationale", "Rubric graded.")))
        return score, rationale
    except Exception:
        return None
    finally:
        if owns_client:
            await http_client.aclose()


async def grade_case(
    *,
    case_key: str,
    question: str,
    context_hint: str,
    expected_facts: list[str],
    contract_type: str,
    json_schema: dict[str, Any] | None,
    rubric: str,
    output: str,
    provider_name: str,
    strict_json_schema: bool,
    require_grounded_citations: bool,
) -> CaseGradingOutcome:
    """Execute 3-stage deterministic + judge grading pipeline on candidate output."""
    sanitized_output = redact_secrets(output)
    schema_arg = json_schema if contract_type == "JSON Schema" else None
    schema_valid, schema_errors, _parsed = grade_json_schema(
        sanitized_output,
        schema_arg,
        strict_json_schema=strict_json_schema,
    )
    citation_grounded, fact_coverage = check_grounded_citations(
        sanitized_output,
        context_hint,
        expected_facts,
    )

    judge_score: float
    judge_rationale: str
    used_live_judge = False

    if provider_name != "mock-deterministic" and schema_valid and citation_grounded:
        live = await _live_judge_score(
            question=question,
            expected_facts=expected_facts,
            rubric=rubric,
            output=sanitized_output,
        )
        if live is not None:
            judge_score, judge_rationale = live
            used_live_judge = True

    if not used_live_judge:
        if not schema_valid:
            first_path = schema_errors[0]["path"] if schema_errors else "$"
            judge_score = 1.8 if len(schema_errors) == 1 else 1.5
            judge_rationale = (
                f"Schema validation failed at {first_path} ({schema_errors[0]['message']})."
            )
        elif not citation_grounded:
            judge_score = 1.5
            judge_rationale = f"Ungrounded response or fabricated path detected for {case_key}."
        elif fact_coverage >= 0.9:
            judge_score = 4.8
            judge_rationale = f"Grounded answer matching schema and expected facts for {case_key}."
        elif fact_coverage >= 0.5:
            judge_score = 4.1
            judge_rationale = f"Partial expected-fact match with valid contract for {case_key}."
        else:
            judge_score = 2.4
            judge_rationale = f"Response omitted required expected assertions for {case_key}."

    failed = (
        (strict_json_schema and not schema_valid)
        or (require_grounded_citations and not citation_grounded)
        or judge_score < 3.0
    )
    verdict: Literal["PASS", "FAIL"] = "FAIL" if failed else "PASS"

    return CaseGradingOutcome(
        verdict=verdict,
        judge_score=round(min(5.0, max(1.0, judge_score)), 2),
        judge_rationale=redact_secrets(judge_rationale),
        schema_valid=schema_valid,
        schema_errors=schema_errors,
        citation_grounded=citation_grounded,
        output=sanitized_output,
        judge_source="llm" if used_live_judge else "heuristic",
    )
