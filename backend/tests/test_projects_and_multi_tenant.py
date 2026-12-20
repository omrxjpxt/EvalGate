from __future__ import annotations

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import OPERATOR_SCOPES, compute_key_hash, generate_api_key
from app.db.seed import seed_database
from app.models.project import ApiKey, Project


async def _create_operator_key(db_session: AsyncSession) -> str:
    raw_key, prefix, salt, digest = generate_api_key()
    db_session.add(
        ApiKey(
            project_id=None,
            name="Test Operator Key",
            key_prefix=prefix,
            key_salt=salt,
            key_hash=digest,
            scopes=list(OPERATOR_SCOPES),
        )
    )
    await db_session.flush()
    return raw_key


async def test_multi_project_create_list_bootstrap_and_isolation(
    client: AsyncClient,
    db_session: AsyncSession,
    seeded_api_key: str,
) -> None:
    await seed_database(db_session)
    operator_key = await _create_operator_key(db_session)
    op_headers = {"Authorization": f"Bearer {operator_key}"}
    ci_headers = {"Authorization": f"Bearer {seeded_api_key}"}

    # Project-scoped CI key sees ONLY its own bound project and cannot create projects.
    scoped_list = await client.get("/api/v1/projects", headers=ci_headers)
    assert scoped_list.status_code == 200
    scoped_data = scoped_list.json()
    assert scoped_data["isOperator"] is False
    assert scoped_data["total"] == 1
    assert scoped_data["items"][0]["slug"] == "acme/codebase-ai"

    forbidden_create = await client.post(
        "/api/v1/projects",
        headers=ci_headers,
        json={"slug": "acme/nope", "name": "Nope"},
    )
    assert forbidden_create.status_code == 403
    assert forbidden_create.json()["error"]["code"] == "INSUFFICIENT_SCOPE"

    # Invalid slug rejected cleanly.
    bad_slug = await client.post(
        "/api/v1/projects",
        headers=op_headers,
        json={"slug": "../evil/repo", "name": "Evil"},
    )
    assert bad_slug.status_code == 422

    # Operator key creates a brand-new project with empty suite/v1.0, policy, and one-time CI key.
    create_resp = await client.post(
        "/api/v1/projects",
        headers=op_headers,
        json={
            "slug": "acme/support-agent",
            "name": "Support Agent",
            "defaultBranch": "main",
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["project"]["slug"] == "acme/support-agent"
    assert created["project"]["name"] == "Support Agent"
    assert created["project"]["defaultSuiteSlug"] == "support-agent-core"
    assert created["project"]["suiteVersion"] == "v1.0"
    assert created["project"]["baselineSha"] is None
    assert created["project"]["runCount"] == 0
    new_ci_key = created["apiKey"]
    new_prefix = created["apiKeyPrefix"]
    assert new_ci_key.startswith(new_prefix)

    # Plaintext key is never stored; only salted SHA-256 digest is persisted.
    stored_key = (
        await db_session.execute(select(ApiKey).where(ApiKey.key_prefix == new_prefix))
    ).scalar_one()
    assert stored_key.key_hash == compute_key_hash(stored_key.key_salt, new_ci_key)
    assert stored_key.key_hash != new_ci_key

    # Duplicate slug returns 409 CONFLICT.
    dup_resp = await client.post(
        "/api/v1/projects",
        headers=op_headers,
        json={"slug": "acme/support-agent", "name": "Dup"},
    )
    assert dup_resp.status_code == 409
    assert dup_resp.json()["error"]["code"] == "PROJECT_ALREADY_EXISTS"

    # Operator key lists both projects.
    op_list = await client.get("/api/v1/projects", headers=op_headers)
    assert op_list.status_code == 200
    op_data = op_list.json()
    assert op_data["isOperator"] is True
    assert op_data["total"] == 2
    assert {p["slug"] for p in op_data["items"]} == {"acme/codebase-ai", "acme/support-agent"}

    # New project-scoped CI key sees only acme/support-agent and gets 404 on acme/codebase-ai.
    new_ci_headers = {"Authorization": f"Bearer {new_ci_key}"}
    new_ci_list = await client.get("/api/v1/projects", headers=new_ci_headers)
    assert new_ci_list.status_code == 200
    assert [p["slug"] for p in new_ci_list.json()["items"]] == ["acme/support-agent"]

    cross_meta = await client.get("/api/v1/projects/acme%2Fcodebase-ai", headers=new_ci_headers)
    assert cross_meta.status_code == 404
    assert cross_meta.json()["error"]["code"] == "PROJECT_NOT_FOUND"

    cross_runs_q = await client.get(
        "/api/v1/runs", headers=new_ci_headers, params={"project": "acme/codebase-ai"}
    )
    assert cross_runs_q.status_code == 404
    assert cross_runs_q.json()["error"]["code"] == "PROJECT_NOT_FOUND"

    cross_runs_hdr = await client.get(
        "/api/v1/runs",
        headers={**new_ci_headers, "X-EvalGate-Project": "acme/codebase-ai"},
    )
    assert cross_runs_hdr.status_code == 404

    # Operator key dynamically selects acme/support-agent and observes clean empty state.
    op_new_runs = await client.get(
        "/api/v1/runs",
        headers={**op_headers, "X-EvalGate-Project": "acme/support-agent"},
    )
    assert op_new_runs.status_code == 200
    assert op_new_runs.json()["total"] == 0
    assert op_new_runs.json()["items"] == []

    op_new_versions = await client.get(
        "/api/v1/suites/support-agent-core/versions",
        headers=op_headers,
        params={"project": "acme/support-agent"},
    )
    assert op_new_versions.status_code == 200
    assert op_new_versions.json()["versions"][0]["version"] == "v1.0"
    assert op_new_versions.json()["versions"][0]["caseCount"] == 0

    op_new_policy = await client.get(
        "/api/v1/policies",
        headers={**op_headers, "X-EvalGate-Project": "acme/support-agent"},
    )
    assert op_new_policy.status_code == 200
    assert op_new_policy.json()["statusCheckContext"] == "evalgate / support-agent-core"

    # Triggering a run on an empty suite fails cleanly with 422 before enqueueing.
    empty_trigger = await client.post(
        "/api/v1/runs",
        headers=new_ci_headers,
        json={
            "branch": "main",
            "commitSha": "abc1234",
            "provider": "mock-deterministic",
            "model": "mock-deterministic",
            "chunking": "regex-512",
        },
    )
    assert empty_trigger.status_code == 422
    assert "no test cases" in empty_trigger.json()["error"]["message"].lower()

    # Original project remains intact.
    orig_proj = (
        await db_session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
    ).scalar_one()
    assert orig_proj.slug == "acme/codebase-ai"


async def test_seed_issue_operator_key(db_session: AsyncSession) -> None:
    raw_op = await seed_database(db_session, issue_operator_key=True)
    assert raw_op is not None and raw_op.startswith("eg_live_")
    op_row = (
        await db_session.execute(select(ApiKey).where(ApiKey.project_id.is_(None)))
    ).scalars().first()
    assert op_row is not None
    assert "projects:write" in op_row.scopes
