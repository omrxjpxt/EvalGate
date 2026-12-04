from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.security import generate_api_key
from app.db.seed import seed_database
from app.db.session import build_engine, get_db
from app.main import create_app
from app.models.project import ApiKey, Project


@pytest.fixture
async def db_engine() -> AsyncIterator[AsyncEngine]:
    engine = build_engine(use_null_pool=True)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def db_session(db_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Run every test inside an isolated outer transaction rolled back on teardown."""
    async with db_engine.connect() as conn:
        outer_tx = await conn.begin()
        session = AsyncSession(
            bind=conn,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
            autoflush=False,
        )
        try:
            yield session
        finally:
            await session.close()
            await outer_tx.rollback()


@pytest.fixture
async def seeded_api_key(db_session: AsyncSession) -> str:
    raw_key, *_ = generate_api_key()
    await seed_database(db_session, raw_api_key=raw_key)
    return raw_key


@pytest.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    app = create_app()

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as async_client:
        yield async_client


async def create_project_key(
    session: AsyncSession,
    *,
    slug: str,
    scopes: list[str] | None = None,
) -> tuple[Project, str]:
    org, name = slug.split("/", 1)
    project = Project(slug=slug, org=org, name=name, default_branch="main")
    session.add(project)
    await session.flush()

    raw_key, prefix, salt, digest = generate_api_key()
    key = ApiKey(
        project_id=project.id,
        name=f"key-{slug}",
        key_prefix=prefix,
        key_salt=salt,
        key_hash=digest,
        scopes=scopes
        or ["runs:read", "suites:read", "suites:write", "policy:read", "policy:write"],
    )
    session.add(key)
    await session.flush()
    return project, raw_key
