from app.schemas.common import CamelModel


class ProjectMetaResponse(CamelModel):
    org: str
    name: str
    full_name: str
    suite_name: str
    suite_version: str
    default_branch: str
    baseline_sha: str | None
