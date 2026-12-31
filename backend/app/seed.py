"""Ready-made examples, so that a visitor sees a working app without waiting for one."""

import json
import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.builder import build
from app.limits import check_copies, lock_limits
from app.models import Message, Project, Run, RunEvent, RunKind, RunStatus, Session, Version, VersionSource, VersionStatus

log = logging.getLogger(__name__)

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
OWNER = "examples"  # Runs need a session. Nobody has this cookie value, because real ones are random.


async def _add_run(db: AsyncSession, project: Project, version: Version, run: Run, events: list[dict], reply: str) -> None:
    """Stores the project with its only version and the run that made it."""
    db.add(project)
    await db.flush()
    db.add(run)
    await db.flush()
    version.project_id, version.run_id = project.id, run.id
    db.add(version)
    await db.flush()
    project.current_version_id = run.candidate_version_id = version.id
    for seq, event in enumerate(events, 1):
        data = event["data"] | ({"id": version.id} if event["type"] == "version" else {})
        db.add(RunEvent(run_id=run.id, seq=seq, type=event["type"], data=data))
    for role, content in (("user", run.prompt), ("alex", reply)):
        db.add(Message(project_id=project.id, run_id=run.id, role=role, content=content))
        await db.flush()


async def seed_examples(db: AsyncSession) -> None:
    """Adds the examples that are not in the database yet, and updates those whose files have changed since."""
    if not await db.get(Session, OWNER):
        db.add(Session(id=OWNER))
        await db.commit()
    for path in sorted(EXAMPLES.glob("*.json")):
        example = json.loads(path.read_text())
        name = f"example-{example['key']}"
        version = await db.get(Version, f"{name}-v1", populate_existing=True)
        if version and version.files == example["files"]:
            continue
        built = await build(example["files"])
        if not built.ok:
            log.error("Example %s does not build: %s", path.name, built.error)
            continue
        if version:
            version.files, version.js, version.css = example["files"], built.js, built.css
            await db.commit()
            continue
        await _add_run(
            db,
            Project(id=name, title=example["title"], is_example=True),
            Version(
                id=f"{name}-v1",
                number=1,
                source=VersionSource.generate,
                status=VersionStatus.ok,
                files=example["files"],
                js=built.js,
                css=built.css,
            ),
            Run(
                id=f"{name}-run",
                project_id=name,
                session_id=OWNER,
                kind=RunKind.example,
                status=RunStatus.succeeded,
                prompt=example["prompt"],
                ip_hash="",
            ),
            example["events"],
            example["reply"],
        )
        await db.commit()


async def copy_example(db: AsyncSession, example: Project, session_id: str, ip_hash: str) -> Project:
    """Gives the visitor their own copy. It does not count as one of their runs, but has its own limit."""
    await lock_limits(db)
    await check_copies(db, ip_hash)
    version = await db.get(Version, example.current_version_id)
    run = await db.get(Run, version.run_id)
    rows = await db.scalars(select(RunEvent).where(RunEvent.run_id == run.id).order_by(RunEvent.seq))
    events = [{"type": e.type, "data": e.data} for e in rows]
    reply = await db.scalar(select(Message.content).where(Message.run_id == run.id, Message.role == "alex"))
    project = Project(session_id=session_id, title=example.title)
    db.add(project)
    await db.flush()
    await _add_run(
        db,
        project,
        Version(
            number=1, source=version.source, status=version.status, files=version.files, js=version.js, css=version.css
        ),
        Run(
            project_id=project.id,
            session_id=session_id,
            kind=RunKind.example,
            status=RunStatus.succeeded,
            prompt=run.prompt,
            ip_hash=ip_hash,
        ),
        events,
        reply,
    )
    await db.commit()
    return project
