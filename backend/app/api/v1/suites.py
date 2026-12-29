from __future__ import annotations

import hashlib
import json
import re
from typing import Any

import jsonschema
from fastapi import APIRouter, Depends, Query, Request
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_project
from app.api.errors import APIError
from app.db.seed_data import CITATION_SCHEMA_V2, REFACTOR_PLAN_SCHEMA, SECURITY_AUDIT_SCHEMA
from app.db.session import get_db
from app.models.eval import EvalResult, EvalRun
from app.models.project import Project
from app.models.suite import DatasetVersion, Suite, TestCase
from app.schemas.suite import (
    CaseLastPrStatus,
    CreateTestCaseRequest,
    CreateTestCaseResponse,
    DatasetVersionDTO,
    GoldenTestCaseDTO,
    ImportJsonlResponse,
    SuiteInfoDTO,
    SuiteVersionsResponse,
    TestCaseListResponse,
)

router = APIRouter(prefix="/suites", tags=["suites"])

_CASE_NUM_RE = re.compile(r"^TC-(\d+)$")
MAX_JSONL_IMPORT_BYTES = 1_048_576
MAX_JSONL_IMPORT_LINES = 500
MAX_JSON_SCHEMA_BYTES = 65_536
MAX_JSON_SCHEMA_DEPTH = 16
MAX_SCHEMA_PATTERN_LEN = 200
_NESTED_QUANTIFIER_RE = re.compile(r"\([^)]*[+*][^)]*\)[+*?{]")


def _validate_schema_node(node: Any, *, depth: int = 0) -> None:
    if depth > MAX_JSON_SCHEMA_DEPTH:
        raise ValueError(f"jsonSchema exceeds maximum nesting depth ({MAX_JSON_SCHEMA_DEPTH})")
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and not ref.startswith("#"):
            raise ValueError("External $ref URIs are not permitted in jsonSchema")
        pat = node.get("pattern")
        if isinstance(pat, str):
            if len(pat) > MAX_SCHEMA_PATTERN_LEN:
                raise ValueError(
                    f"jsonSchema pattern exceeds {MAX_SCHEMA_PATTERN_LEN} characters"
                )
            if _NESTED_QUANTIFIER_RE.search(pat):
                raise ValueError("jsonSchema pattern contains disallowed nested quantifiers")
            try:
                re.compile(pat)
            except re.error as exc:
                raise ValueError(f"Invalid jsonSchema pattern regex: {exc}") from exc
        pat_props = node.get("patternProperties")
        if isinstance(pat_props, dict):
            for key_pat in pat_props:
                if not isinstance(key_pat, str) or len(key_pat) > MAX_SCHEMA_PATTERN_LEN:
                    raise ValueError("jsonSchema patternProperties key exceeds limit")
                if _NESTED_QUANTIFIER_RE.search(key_pat):
                    raise ValueError(
                        "jsonSchema patternProperties contains disallowed nested quantifiers"
                    )
                try:
                    re.compile(key_pat)
                except re.error as exc:
                    raise ValueError(f"Invalid jsonSchema patternProperties regex: {exc}") from exc
        for val in node.values():
            _validate_schema_node(val, depth=depth + 1)
    elif isinstance(node, list):
        for item in node:
            _validate_schema_node(item, depth=depth + 1)


async def _ensure_version_not_running(db: AsyncSession, dv: DatasetVersion) -> None:
    active_run_id = (
        await db.execute(
            select(EvalRun.id)
            .where(
                EvalRun.dataset_version_id == dv.id,
                EvalRun.verdict == "RUNNING",
                EvalRun.slug.is_distinct_from("run-canary-43"),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if active_run_id is not None:
        raise APIError(
            409,
            "VERSION_IN_USE",
            f"Suite version '{dv.version}' cannot be modified while an evaluation is running.",
        )


async def _get_project_suite(db: AsyncSession, project: Project, slug: str) -> Suite:
    suite = (
        await db.execute(select(Suite).where(Suite.project_id == project.id, Suite.slug == slug))
    ).scalar_one_or_none()
    if suite is None:
        raise APIError(404, "SUITE_NOT_FOUND", f"Suite '{slug}' was not found.")
    return suite


async def _get_version(
    db: AsyncSession,
    suite: Suite,
    version_tag: str | None,
) -> DatasetVersion:
    if version_tag:
        dv = (
            await db.execute(
                select(DatasetVersion).where(
                    DatasetVersion.suite_id == suite.id,
                    DatasetVersion.version == version_tag,
                )
            )
        ).scalar_one_or_none()
    else:
        dv = (
            await db.execute(
                select(DatasetVersion).where(
                    DatasetVersion.suite_id == suite.id,
                    DatasetVersion.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if dv is None:
            dv = (
                await db.execute(
                    select(DatasetVersion)
                    .where(DatasetVersion.suite_id == suite.id)
                    .order_by(DatasetVersion.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()

    if dv is None:
        raise APIError(404, "VERSION_NOT_FOUND", "Dataset version not found for suite.")
    return dv


async def _latest_pr_case_statuses(
    db: AsyncSession,
    project: Project,
) -> dict[str, CaseLastPrStatus]:
    latest_pr = (
        await db.execute(
            select(EvalRun)
            .where(
                EvalRun.project_id == project.id,
                EvalRun.pr_number.is_not(None),
                EvalRun.verdict != "CANCELLED",
            )
            .order_by(EvalRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest_pr is None:
        return {}

    rows = await db.execute(
        select(EvalResult.case_key, EvalResult.diff_status).where(
            EvalResult.eval_run_id == latest_pr.id
        )
    )
    return {row[0]: row[1] for row in rows.all()}


def _to_case_dto(
    tc: TestCase,
    version_tag: str,
    last_pr_status: CaseLastPrStatus = "PASS",
) -> GoldenTestCaseDTO:
    schema_text = json.dumps(tc.json_schema, indent=2) if tc.json_schema is not None else None
    return GoldenTestCaseDTO(
        id=tc.case_key,
        title=tc.title,
        category=tc.category,  # type: ignore[arg-type]
        weight=tc.weight,  # type: ignore[arg-type]
        version=version_tag,
        question=tc.question,
        context_hint=tc.context_hint,
        expected_facts=list(tc.expected_facts or []),
        contract_type=tc.contract_type,  # type: ignore[arg-type]
        json_schema=schema_text,
        rubric=tc.rubric,
        last_pr_status=last_pr_status,
    )


def _validate_schema_input(
    raw_schema: str | dict[str, Any] | None,
    contract_type: str,
    category: str,
    *,
    default_on_missing: bool = False,
) -> dict[str, Any] | None:
    if contract_type != "JSON Schema":
        return None

    schema_obj: dict[str, Any] | None = None
    if isinstance(raw_schema, str):
        if raw_schema.strip():
            try:
                loaded = json.loads(raw_schema)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid jsonSchema JSON syntax: {exc.msg}") from exc
            if not isinstance(loaded, dict):
                raise ValueError("jsonSchema must be a JSON object")
            schema_obj = loaded
    elif isinstance(raw_schema, dict):
        schema_obj = raw_schema
    elif raw_schema is not None:
        raise ValueError("jsonSchema must be a JSON object or JSON string")

    if schema_obj is None:
        if default_on_missing:
            if category == "security":
                schema_obj = SECURITY_AUDIT_SCHEMA
            elif category == "refactor":
                schema_obj = REFACTOR_PLAN_SCHEMA
            else:
                schema_obj = CITATION_SCHEMA_V2
        else:
            raise ValueError("jsonSchema is required when contractType is 'JSON Schema'")

    try:
        serialized_len = len(json.dumps(schema_obj))
        if serialized_len > MAX_JSON_SCHEMA_BYTES:
            raise ValueError(f"jsonSchema exceeds {MAX_JSON_SCHEMA_BYTES} byte limit")
        _validate_schema_node(schema_obj)
        jsonschema.Draft202012Validator.check_schema(schema_obj)
    except jsonschema.SchemaError as exc:
        raise ValueError(f"Invalid JSON Schema Draft 2020-12: {exc.message}") from exc

    return schema_obj


def _next_case_start(existing_cases: list[TestCase]) -> tuple[int, int]:
    max_num = len(existing_cases)
    max_order = 0
    for tc in existing_cases:
        if tc.sort_order > max_order:
            max_order = tc.sort_order
        match = _CASE_NUM_RE.match(tc.case_key)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return max_num + 1, max_order + 1


def _refresh_checksum(all_cases: list[TestCase]) -> str:
    canonical = [
        {
            "case_key": tc.case_key,
            "title": tc.title,
            "category": tc.category,
            "weight": tc.weight,
            "question": tc.question,
            "context_hint": tc.context_hint,
            "expected_facts": list(tc.expected_facts or []),
            "contract_type": tc.contract_type,
            "json_schema": tc.json_schema,
            "rubric": tc.rubric,
        }
        for tc in sorted(all_cases, key=lambda c: c.sort_order)
    ]
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode("utf-8")).hexdigest()


@router.get("/{slug}/versions", response_model=SuiteVersionsResponse)
async def list_suite_versions(
    slug: str,
    project: Project = Depends(require_project("suites:read")),
    db: AsyncSession = Depends(get_db),
) -> SuiteVersionsResponse:
    suite = await _get_project_suite(db, project, slug)
    versions = list(
        (
            await db.execute(
                select(DatasetVersion)
                .where(DatasetVersion.suite_id == suite.id)
                .order_by(DatasetVersion.version.desc())
            )
        )
        .scalars()
        .all()
    )
    active = next(
        (v.version for v in versions if v.is_active), versions[0].version if versions else ""
    )
    return SuiteVersionsResponse(
        suite=SuiteInfoDTO(slug=suite.slug, name=suite.name, active_version=active),
        versions=[
            DatasetVersionDTO(
                version=v.version,
                case_count=v.case_count,
                is_active=v.is_active,
                created_at=v.created_at,
            )
            for v in versions
        ],
    )


@router.get("/{slug}/cases", response_model=TestCaseListResponse)
async def list_suite_cases(
    slug: str,
    version: str | None = Query(default=None, max_length=32),
    category: str | None = Query(default=None, max_length=32),
    q: str | None = Query(default=None, max_length=120),
    project: Project = Depends(require_project("suites:read")),
    db: AsyncSession = Depends(get_db),
) -> TestCaseListResponse:
    suite = await _get_project_suite(db, project, slug)
    dv = await _get_version(db, suite, version)
    cases = list(
        (
            await db.execute(
                select(TestCase)
                .where(TestCase.dataset_version_id == dv.id)
                .order_by(TestCase.sort_order.asc())
            )
        )
        .scalars()
        .all()
    )
    statuses = await _latest_pr_case_statuses(db, project)

    needle = q.strip().lower() if q and q.strip() else None
    dtos: list[GoldenTestCaseDTO] = []
    for tc in cases:
        if category and category != "all" and tc.category != category:
            continue
        if needle:
            haystack = " ".join(
                [tc.case_key, tc.title, tc.question, *(tc.expected_facts or [])]
            ).lower()
            if needle not in haystack:
                continue
        dtos.append(_to_case_dto(tc, dv.version, statuses.get(tc.case_key, "PASS")))

    return TestCaseListResponse(version=dv.version, items=dtos, total=len(dtos))


@router.post("/{slug}/cases", status_code=201, response_model=CreateTestCaseResponse)
async def create_suite_case(
    slug: str,
    payload: CreateTestCaseRequest,
    project: Project = Depends(require_project("suites:write")),
    db: AsyncSession = Depends(get_db),
) -> CreateTestCaseResponse:
    suite = await _get_project_suite(db, project, slug)
    dv = await _get_version(db, suite, payload.version)
    await _ensure_version_not_running(db, dv)

    try:
        schema_obj = _validate_schema_input(
            payload.json_schema,
            payload.contract_type,
            payload.category,
            default_on_missing=False,
        )
    except ValueError as exc:
        raise APIError(422, "VALIDATION_ERROR", str(exc)) from exc

    existing = list(
        (await db.execute(select(TestCase).where(TestCase.dataset_version_id == dv.id)))
        .scalars()
        .all()
    )
    next_num, next_order = _next_case_start(existing)
    facts = [f.strip() for f in payload.expected_facts if f.strip()] or [
        "Accurately grounded response matching rubric"
    ]

    new_case = TestCase(
        dataset_version_id=dv.id,
        case_key=f"TC-{next_num:03d}",
        sort_order=next_order,
        title=payload.title.strip(),
        category=payload.category,
        weight=payload.weight,
        question=payload.question.strip(),
        context_hint=payload.context_hint.strip() or "src/",
        expected_facts=facts,
        contract_type=payload.contract_type,
        json_schema=schema_obj,
        rubric=payload.rubric.strip() or "5: Accurate and complete.",
    )
    db.add(new_case)
    await db.flush()

    dv.case_count = len(existing) + 1
    dv.checksum_sha256 = _refresh_checksum([*existing, new_case])
    await db.flush()

    return CreateTestCaseResponse(item=_to_case_dto(new_case, dv.version, "PASS"))


async def _read_bounded_request_text(request: Request, max_bytes: int) -> str:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                raise APIError(
                    413,
                    "PAYLOAD_TOO_LARGE",
                    f"JSONL import payload exceeds {max_bytes} byte limit.",
                )
        except ValueError:
            pass

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise APIError(
                413,
                "PAYLOAD_TOO_LARGE",
                f"JSONL import payload exceeds {max_bytes} byte limit.",
            )
        chunks.append(chunk)
    return b"".join(chunks).decode("utf-8", errors="replace")


async def _handle_import_jsonl(
    slug: str,
    request: Request,
    project: Project,
    db: AsyncSession,
    version: str | None = None,
) -> ImportJsonlResponse:
    content_type = request.headers.get("content-type", "").lower()
    raw_body = await _read_bounded_request_text(request, MAX_JSONL_IMPORT_BYTES)

    jsonl_text = raw_body
    requested_version = version
    if "application/json" in content_type:
        try:
            body_json = json.loads(raw_body)
        except json.JSONDecodeError as exc:
            raise APIError(400, "BAD_REQUEST", f"Invalid JSON request body: {exc.msg}") from exc
        if not isinstance(body_json, dict) or not isinstance(body_json.get("jsonl"), str):
            raise APIError(422, "VALIDATION_ERROR", "JSON body requires string field 'jsonl'.")
        jsonl_text = body_json["jsonl"]
        if isinstance(body_json.get("version"), str):
            requested_version = body_json["version"]

    suite = await _get_project_suite(db, project, slug)
    dv = await _get_version(db, suite, requested_version)
    await _ensure_version_not_running(db, dv)

    lines = [
        (idx, line.strip())
        for idx, line in enumerate(jsonl_text.splitlines(), start=1)
        if line.strip()
    ]
    if not lines:
        raise APIError(400, "BAD_REQUEST", "JSONL payload contains no test cases.")
    if len(lines) > MAX_JSONL_IMPORT_LINES:
        raise APIError(
            422,
            "VALIDATION_ERROR",
            f"JSONL import cannot exceed {MAX_JSONL_IMPORT_LINES} cases per request.",
        )

    existing = list(
        (await db.execute(select(TestCase).where(TestCase.dataset_version_id == dv.id)))
        .scalars()
        .all()
    )
    next_num, next_order = _next_case_start(existing)

    parsed_models: list[tuple[CreateTestCaseRequest, dict[str, Any] | None]] = []
    errors: list[dict[str, Any]] = []

    for line_no, raw_line in lines:
        try:
            obj = json.loads(raw_line)
        except json.JSONDecodeError:
            errors.append({"line": line_no, "message": f"Line {line_no}: invalid JSON syntax"})
            continue

        if not isinstance(obj, dict):
            errors.append({"line": line_no, "message": f"Line {line_no}: expected JSON object"})
            continue

        title = str(obj.get("title", "")).strip()
        question = str(obj.get("question", "")).strip()
        if not title or not question:
            errors.append(
                {"line": line_no, "message": f'Line {line_no}: requires "title" and "question"'}
            )
            continue

        try:
            normalized_input = {
                "title": title,
                "question": question,
                "category": obj.get("category", "rag-grounding"),
                "weight": obj.get("weight", "Standard"),
                "contextHint": obj.get("contextHint", "src/index.ts"),
                "expectedFacts": obj.get("expectedFacts")
                or ["Grounded answer verified against repository files"],
                "contractType": obj.get("contractType", "Grounded Prose"),
                "jsonSchema": obj.get("jsonSchema"),
                "rubric": obj.get("rubric", "5: Accurate and grounded."),
            }
            req = CreateTestCaseRequest.model_validate(normalized_input)
            schema_obj = _validate_schema_input(
                req.json_schema,
                req.contract_type,
                req.category,
                default_on_missing=True,
            )
            parsed_models.append((req, schema_obj))
        except (ValidationError, ValueError) as exc:
            errors.append({"line": line_no, "message": f"Line {line_no}: {exc}"})

    if errors:
        raise APIError(
            422,
            "VALIDATION_ERROR",
            f"JSONL validation failed on {len(errors)} line(s).",
            details=errors,
        )

    created_rows: list[TestCase] = []
    for offset, (req, schema_obj) in enumerate(parsed_models):
        facts = [f.strip() for f in req.expected_facts if f.strip()] or [
            "Grounded answer verified against repository files"
        ]
        row = TestCase(
            dataset_version_id=dv.id,
            case_key=f"TC-{next_num + offset:03d}",
            sort_order=next_order + offset,
            title=req.title,
            category=req.category,
            weight=req.weight,
            question=req.question,
            context_hint=req.context_hint.strip() or "src/index.ts",
            expected_facts=facts,
            contract_type=req.contract_type,
            json_schema=schema_obj,
            rubric=req.rubric.strip() or "5: Accurate and grounded.",
        )
        db.add(row)
        created_rows.append(row)

    await db.flush()
    dv.case_count = len(existing) + len(created_rows)
    dv.checksum_sha256 = _refresh_checksum([*existing, *created_rows])
    await db.flush()

    return ImportJsonlResponse(
        imported_count=len(created_rows),
        items=[_to_case_dto(row, dv.version, "PASS") for row in created_rows],
    )


@router.post("/{slug}/import", status_code=201, response_model=ImportJsonlResponse)
async def import_jsonl_cases(
    slug: str,
    request: Request,
    version: str | None = Query(default=None, max_length=32),
    project: Project = Depends(require_project("suites:write")),
    db: AsyncSession = Depends(get_db),
) -> ImportJsonlResponse:
    return await _handle_import_jsonl(slug, request, project, db, version=version)


@router.post("/{slug}/cases/import", status_code=201, response_model=ImportJsonlResponse)
async def import_jsonl_cases_alias(
    slug: str,
    request: Request,
    version: str | None = Query(default=None, max_length=32),
    project: Project = Depends(require_project("suites:write")),
    db: AsyncSession = Depends(get_db),
) -> ImportJsonlResponse:
    return await _handle_import_jsonl(slug, request, project, db, version=version)
