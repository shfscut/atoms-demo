from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict

from app.builder import Files

MAX_PROMPT = 2000


def _prompt(value: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= MAX_PROMPT:
        raise ValueError
    return value


class PromptIn(BaseModel):
    prompt: Annotated[str, AfterValidator(_prompt)]


class MessageIn(BaseModel):
    content: Annotated[str, AfterValidator(_prompt)]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ProjectSummary(Out):
    id: str
    title: str
    created_at: datetime


class HomeOut(Out):
    projects: list[ProjectSummary]
    examples: list[ProjectSummary]
    remaining: int
    limit: str | None  # Why nothing more can be started today.


class VersionSummary(Out):
    id: str
    number: int
    source: str
    status: str
    base_version_id: str | None
    run_id: str | None
    created_at: datetime


class VersionOut(VersionSummary):
    files: Files
    js: str
    css: str
    error: dict | None


class EventOut(Out):
    seq: int
    type: str
    data: dict


class RunOut(Out):
    id: str
    kind: str
    status: str
    prompt: str
    repair_count: int
    end_reason: str | None
    created_at: datetime
    events: list[EventOut]


class ProjectOut(Out):
    id: str
    title: str
    is_example: bool
    current_version_id: str | None
    versions: list[VersionSummary]
    runs: list[RunOut]
    remaining: int
    limit: str | None  # Why nothing more can be started today.


class StartedOut(Out):
    project_id: str
    run_id: str


class CopiedOut(Out):
    project_id: str


class RestoredOut(Out):
    version_id: str
