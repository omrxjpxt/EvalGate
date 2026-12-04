from __future__ import annotations

import hashlib
import json
from typing import Any

from app.db.seed import _default_output
from app.db.seed_data import PR_42_DETAILED_CASES
from app.providers.base import ProviderResult


class MockDeterministicProvider:
    """Zero-cost deterministic provider for offline dev, CI, and smoke tests."""

    async def generate(
        self,
        *,
        case_key: str,
        title: str,
        category: str,
        question: str,
        context_hint: str,
        expected_facts: list[str],
        contract_type: str,
        json_schema: dict[str, Any] | None,
        model: str,
        chunking: str,
        branch: str,
        commit_sha: str,
        target_url: str | None = None,
    ) -> ProviderResult:
        seed_input = f"{case_key}:{branch}:{commit_sha}:{model}:{chunking}".encode()
        digest = int(hashlib.sha256(seed_input).hexdigest()[:8], 16)
        latency_ms = 240 + (digest % 220)
        prompt_tokens = 1280 + (digest % 540)
        completion_tokens = 140 + (digest % 90)

        is_ast_regression_branch = "ast" in branch.lower() or (
            "ast-treesitter" in chunking and branch != "main" and not branch.startswith("fix/")
        )
        is_fenced_branch = "fenced" in branch.lower() or "broken-json" in branch.lower()

        if is_fenced_branch and contract_type == "JSON Schema":
            raw_json = _default_output(
                {
                    "title": title,
                    "category": category,
                    "context_hint": context_hint,
                    "expected_facts": expected_facts,
                    "contract_type": contract_type,
                    "json_schema": json_schema,
                }
            )
            return ProviderResult(
                output=f"```json\n{raw_json}\n```",
                latency_ms=latency_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=0.0,
                retrieved_chunks=2,
            )

        if is_ast_regression_branch and case_key in PR_42_DETAILED_CASES:
            cand = PR_42_DETAILED_CASES[case_key]["candidate"]
            return ProviderResult(
                output=str(cand["output"]),
                latency_ms=int(cand["latency_ms"]),
                prompt_tokens=int(cand["prompt_tokens"]),
                completion_tokens=210,
                cost_usd=0.0,
                retrieved_chunks=int(cand["retrieved_chunks"]),
            )

        # Deterministic baseline-style failure on TC-006 under regex-512 on main if configured,
        # otherwise clean schema-valid and fact-grounded pass response.
        if case_key == "TC-006" and branch == "main" and commit_sha == "a81c4f2":
            base_detail = PR_42_DETAILED_CASES["TC-006"]["baseline"]
            return ProviderResult(
                output=str(base_detail["output"]),
                latency_ms=int(base_detail["latency_ms"]),
                prompt_tokens=int(base_detail["prompt_tokens"]),
                completion_tokens=180,
                cost_usd=0.0,
                retrieved_chunks=int(base_detail["retrieved_chunks"]),
            )

        if case_key in ("TC-003", "TC-004") and case_key in PR_42_DETAILED_CASES:
            base_case = PR_42_DETAILED_CASES[case_key]["baseline"]
            return ProviderResult(
                output=str(base_case["output"]),
                latency_ms=latency_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=0.0,
                retrieved_chunks=int(base_case["retrieved_chunks"]),
            )

        if contract_type == "JSON Schema" and json_schema is not None and not expected_facts:
            output = json.dumps({"answer": title, "confidence": 0.92, "citations": []}, indent=2)
        else:
            output = _default_output(
                {
                    "title": title,
                    "category": category,
                    "context_hint": context_hint,
                    "expected_facts": expected_facts or [f"Verified {title}"],
                    "contract_type": contract_type,
                    "json_schema": json_schema,
                }
            )

        return ProviderResult(
            output=output,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=0.0,
            retrieved_chunks=4 if chunking == "regex-512" else 3,
        )
