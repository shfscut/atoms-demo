from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, BeforeValidator
from sqlalchemy import DateTime, ForeignKey, Index, Numeric, String, Text, UniqueConstraint, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.builder import Files


class RunStatus(StrEnum):
    queued = "queued"
    working = "working"
    building = "building"
    verifying = "verifying"
    succeeded = "succeeded"
    failed = "failed"
    unverified = "unverified"
    stopped = "stopped"
    interrupted = "interrupted"


ACTIVE = (RunStatus.queued, RunStatus.working, RunStatus.building, RunStatus.verifying)


class RunKind(StrEnum):
    generate = "generate"
    edit = "edit"
    break_ = "break"
    repair = "repair"
    retry = "retry"
    example = "example"  # A ready-made one, not counted against any limit.


class VersionStatus(StrEnum):
    pending = "pending"
    ok = "ok"
    error = "error"
    unverified = "unverified"


class VersionSource(StrEnum):
    generate = "generate"
    edit = "edit"
    repair = "repair"
    break_ = "break"
    restore = "restore"


def _cut(limit: int) -> BeforeValidator:
    return BeforeValidator(lambda value: str(value)[:limit])


class ErrorInfo(BaseModel):
    kind: Literal["build", "runtime", "blank", "test"]
    name: Annotated[str, _cut(100)] = ""
    message: Annotated[str, _cut(1000)] = ""
    stack: Annotated[str, _cut(3000)] = ""


def _id() -> str:
    return uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        RunStatus: String(20),
        RunKind: String(20),
        VersionStatus: String(20),
        VersionSource: String(20),
    }


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[str] = mapped_column(primary_key=True, default=_id)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow)


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(primary_key=True, default=_id)
    session_id: Mapped[str | None] = mapped_column(ForeignKey("sessions.id"), index=True)
    title: Mapped[str]
    current_version_id: Mapped[str | None] = mapped_column(ForeignKey("versions.id", use_alter=True))
    is_example: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow)


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(primary_key=True, default=_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    kind: Mapped[RunKind]
    status: Mapped[RunStatus] = mapped_column(default=RunStatus.queued)
    prompt: Mapped[str] = mapped_column(Text, default="")
    repair_count: Mapped[int] = mapped_column(default=0)
    base_version_id: Mapped[str | None] = mapped_column(ForeignKey("versions.id", use_alter=True))
    candidate_version_id: Mapped[str | None] = mapped_column(ForeignKey("versions.id", use_alter=True))
    # The latest files and error, kept so that a failed run can be retried.
    last_files: Mapped[Files | None] = mapped_column(JSONB)
    last_error: Mapped[dict | None] = mapped_column(JSONB)
    app_data: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str] = mapped_column(default="")
    tokens_in: Mapped[int] = mapped_column(default=0)
    tokens_out: Mapped[int] = mapped_column(default=0)
    cost_cny: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal(0))
    end_reason: Mapped[str | None] = mapped_column(Text)
    ip_hash: Mapped[str] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)

    __table_args__ = (
        Index(
            "one_active_run_per_project",
            "project_id",
            unique=True,
            postgresql_where=status.in_([s.value for s in ACTIVE]),
        ),
    )


class Version(Base):
    __tablename__ = "versions"
    id: Mapped[str] = mapped_column(primary_key=True, default=_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    number: Mapped[int]
    source: Mapped[VersionSource]
    status: Mapped[VersionStatus] = mapped_column(default=VersionStatus.pending)
    base_version_id: Mapped[str | None] = mapped_column(ForeignKey("versions.id"))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"))
    files: Mapped[Files] = mapped_column(JSONB)
    js: Mapped[str] = mapped_column(Text)
    css: Mapped[str] = mapped_column(Text)
    error: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow)

    __table_args__ = (UniqueConstraint("project_id", "number"),)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"))
    role: Mapped[str]  # user, emma, alex or system
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow)


class RunEvent(Base):
    __tablename__ = "run_events"
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    seq: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str]
    data: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow)


class ModelCall(Base):
    """One call to a model, for finding out why a run went the way it did. Never shown to visitors."""

    __tablename__ = "model_calls"
    id: Mapped[str] = mapped_column(primary_key=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"), index=True)
    agent: Mapped[str]
    model: Mapped[str]
    status: Mapped[str] = mapped_column(default="running")  # Stays so if the process dies. Then: ok, error
    error: Mapped[str | None] = mapped_column(Text)
    input: Mapped[list[dict]] = mapped_column(JSONB)
    output: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    tokens_in: Mapped[int] = mapped_column(default=0)
    tokens_out: Mapped[int] = mapped_column(default=0)
    prompt_hash: Mapped[str]  # of the instructions, without the request
    code_hash: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)
    ended_at: Mapped[datetime | None]


async def add_version(db: AsyncSession, project_id: str, source: VersionSource, **fields) -> Version:
    """Adds the next version. The one-active-run rule keeps two callers from racing for a number."""
    latest = await db.scalar(select(func.max(Version.number)).where(Version.project_id == project_id))
    version = Version(project_id=project_id, number=(latest or 0) + 1, source=source, **fields)
    db.add(version)
    await db.flush()
    return version
