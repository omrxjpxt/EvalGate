from __future__ import annotations

import re

from pydantic import Field, field_validator

from app.core.security import is_valid_project_slug
from app.schemas.common import CamelModel, StrictCamelModel

_BRANCH_RE = re.compile(r"^[^\s\x00-\x1f\x7f]{1,120}$")
_SUITE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,119}$")


class ProjectMetaResponse(CamelModel):
    org: str
    name: str
    full_name: str
    suite_name: str
    suite_version: str
    default_branch: str
    baseline_sha: str | None


class ProjectSummaryDTO(CamelModel):
    slug: str
    org: str
    name: str
    default_branch: str
    default_suite_slug: str
    suite_version: str
    baseline_sha: str | None = None
    run_count: int = 0


class ProjectListResponse(CamelModel):
    items: list[ProjectSummaryDTO]
    total: int
    is_operator: bool = False


class CreateProjectRequest(StrictCamelModel):
    slug: str = Field(min_length=3, max_length=129)
    name: str = Field(min_length=1, max_length=120)
    default_branch: str = Field(default="main", min_length=1, max_length=120)
    default_suite_slug: str | None = Field(default=None, max_length=120)

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, value: str) -> str:
        cleaned = value.strip()
        if not is_valid_project_slug(cleaned):
            raise ValueError(
                "slug must match 'owner/repo' (lowercase alphanumeric, '.', '_', or '-')."
            )
        return cleaned

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name must not be empty.")
        return cleaned

    @field_validator("default_branch")
    @classmethod
    def _validate_branch(cls, value: str) -> str:
        cleaned = value.strip()
        if not _BRANCH_RE.match(cleaned) or ".." in cleaned:
            raise ValueError("defaultBranch contains invalid characters.")
        return cleaned

    @field_validator("default_suite_slug")
    @classmethod
    def _validate_suite_slug(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not _SUITE_SLUG_RE.match(cleaned) or ".." in cleaned:
            raise ValueError(
                "defaultSuiteSlug must contain lowercase alphanumeric, '.', '_', or '-' only."
            )
        return cleaned


class CreateProjectResponse(CamelModel):
    project: ProjectSummaryDTO
    api_key: str
    api_key_prefix: str
