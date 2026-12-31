import json
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import events
from app.db import get_db
from app.limits import client_ip, hash_ip, limit_today, remaining
from app.models import Project, Run, RunEvent, RunKind, Session, Version
from app.runs.manager import CheckReport, Report, RunManager
from app.runs.restore import restore_version
from app.schemas import (
    CopiedOut,
    EventOut,
    HomeOut,
    MessageIn,
    ProjectOut,
    ProjectSummary,
    PromptIn,
    RestoredOut,
    RunOut,
    StartedOut,
    VersionOut,
    VersionSummary,
)
from app.seed import copy_example
from app.session import NotFound, current_session, editable_project, owned_project

router = APIRouter(prefix="/api")

Db = Annotated[AsyncSession, Depends(get_db)]
Visitor = Annotated[Session, Depends(current_session)]


def get_manager(request: Request) -> RunManager:
    return request.app.state.manager


Manager = Annotated[RunManager, Depends(get_manager)]


async def visible_version(version_id: str, db: Db, visitor: Visitor) -> Version:
    if (version := await db.get(Version, version_id)) is None:
        raise NotFound
    await owned_project(db, visitor, version.project_id)
    return version


async def own_run(run_id: str, db: Db, visitor: Visitor) -> Run:
    run = await db.get(Run, run_id)
    if run is None or run.session_id != visitor.id:
        raise NotFound
    return run


VisibleVersion = Annotated[Version, Depends(visible_version)]
OwnRun = Annotated[Run, Depends(own_run)]


@router.get("/projects")
async def home(request: Request, db: Db, visitor: Visitor, manager: Manager) -> HomeOut:
    ip_hash = hash_ip(client_ip(request))

    async def list_projects(condition) -> list[ProjectSummary]:
        rows = await db.scalars(select(Project).where(condition).order_by(Project.created_at.desc()))
        return [ProjectSummary.model_validate(p) for p in rows]

    return HomeOut(
        projects=await list_projects(Project.session_id == visitor.id),
        examples=await list_projects(Project.is_example),
        remaining=await remaining(db, visitor.id, ip_hash),
        limit=await limit_today(db, visitor.id, ip_hash, manager.in_flight()),
    )


@router.post("/projects", status_code=201)
async def create_project(body: PromptIn, request: Request, db: Db, visitor: Visitor, manager: Manager) -> StartedOut:
    ip_hash = hash_ip(client_ip(request))
    project = Project(session_id=visitor.id, title=body.prompt.splitlines()[0][:20])
    run = await manager.start(
        project, RunKind.generate, prompt=body.prompt, session_id=visitor.id, ip_hash=ip_hash
    )
    return StartedOut(project_id=project.id, run_id=run.id)


@router.get("/projects/{project_id}")
async def get_project(project_id: str, request: Request, db: Db, visitor: Visitor, manager: Manager) -> ProjectOut:
    ip_hash = hash_ip(client_ip(request))
    # Read everything from one snapshot. The page continues from the last event it gets here, so a status older
    # than that event would never be corrected.
    await db.commit()
    await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    project = await owned_project(db, visitor, project_id)
    versions = await db.scalars(select(Version).where(Version.project_id == project.id).order_by(Version.number))
    runs = list(await db.scalars(select(Run).where(Run.project_id == project.id).order_by(Run.created_at)))
    run_events = defaultdict(list)
    rows = select(RunEvent).where(RunEvent.run_id.in_([r.id for r in runs])).order_by(RunEvent.run_id, RunEvent.seq)
    for event in await db.scalars(rows):
        run_events[event.run_id].append(EventOut.model_validate(event))
    return ProjectOut(
        id=project.id,
        title=project.title,
        is_example=project.is_example,
        current_version_id=project.current_version_id,
        versions=[VersionSummary.model_validate(v) for v in versions],
        runs=[
            RunOut(**{name: getattr(r, name) for name in RunOut.model_fields if name != "events"}, events=run_events[r.id])
            for r in runs
        ],
        remaining=await remaining(db, visitor.id, ip_hash),
        limit=await limit_today(db, visitor.id, ip_hash, manager.in_flight()),
    )


@router.post("/projects/{project_id}/copy", status_code=201)
async def copy_project(project_id: str, request: Request, db: Db, visitor: Visitor) -> CopiedOut:
    example = await owned_project(db, visitor, project_id)
    if not example.is_example:
        raise NotFound
    project = await copy_example(db, example, visitor.id, hash_ip(client_ip(request)))
    return CopiedOut(project_id=project.id)


@router.post("/projects/{project_id}/messages", status_code=201)
async def send_message(
    project_id: str, body: MessageIn, request: Request, db: Db, visitor: Visitor, manager: Manager
) -> StartedOut:
    project = await editable_project(db, visitor, project_id)
    ip_hash = hash_ip(client_ip(request))
    run = await manager.start(project.id, RunKind.edit, prompt=body.content, session_id=visitor.id, ip_hash=ip_hash)
    return StartedOut(project_id=project.id, run_id=run.id)


@router.post("/projects/{project_id}/retry", status_code=201)
async def retry(project_id: str, request: Request, db: Db, visitor: Visitor, manager: Manager) -> StartedOut:
    project = await editable_project(db, visitor, project_id)
    ip_hash = hash_ip(client_ip(request))
    run = await manager.retry(project.id, session_id=visitor.id, ip_hash=ip_hash)
    return StartedOut(project_id=project.id, run_id=run.id)


@router.post("/projects/{project_id}/break", status_code=201)
async def break_project(project_id: str, request: Request, db: Db, visitor: Visitor, manager: Manager) -> StartedOut:
    project = await editable_project(db, visitor, project_id)
    ip_hash = hash_ip(client_ip(request))
    run = await manager.start_break(project.id, session_id=visitor.id, ip_hash=ip_hash)
    return StartedOut(project_id=project.id, run_id=run.id)


@router.get("/versions/{version_id}")
async def get_version(version: VisibleVersion) -> VersionOut:
    return VersionOut.model_validate(version)


@router.post("/versions/{version_id}/restore", status_code=201)
async def restore(version: VisibleVersion, db: Db, visitor: Visitor) -> RestoredOut:
    await editable_project(db, visitor, version.project_id)
    restored = await restore_version(db, version)
    return RestoredOut(version_id=restored.id)


@router.post("/versions/{version_id}/reports", status_code=204)
async def report_version(version: VisibleVersion, report: Report, request: Request, manager: Manager) -> None:
    await manager.report(version.id, report, ip_hash=hash_ip(client_ip(request)))


@router.post("/versions/{version_id}/tests", status_code=204)
async def report_tests(version: VisibleVersion, report: CheckReport, manager: Manager) -> None:
    manager.report_tests(version.id, report)


@router.post("/runs/{run_id}/stop", status_code=204)
async def stop_run(run: OwnRun, manager: Manager) -> None:
    await manager.stop(run.id)


@router.get("/runs/{run_id}/events")
async def run_events(run: OwnRun, db: Db, after: int = 0, last_event_id: Annotated[int | None, Header()] = None):
    await db.close()  # The stream can stay open for minutes and must not keep a connection.

    async def body() -> AsyncIterator[str]:
        async for event in events.stream(run.id, last_event_id if last_event_id is not None else after):
            if event is None:
                yield ": ping\n\n"
            else:
                data = json.dumps(event.data, ensure_ascii=False)
                yield f"id: {event.seq}\nevent: {event.type}\ndata: {data}\n\n"

    return StreamingResponse(
        body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
