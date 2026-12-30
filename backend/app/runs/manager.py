"""Runs a user request from prompt to a verified version. All flow decisions are made here, not by the model."""

import asyncio
import logging
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import events
from app.agents.alex import HISTORY_LIMIT, AlexResult, AlexTask
from app.agents.llm import ModelUnavailable, Usage
from app.builder import BuildResult, Files
from app.db import session_factory
from app.limits import cost_cny
from app.models import (
    ACTIVE,
    ErrorInfo,
    Message,
    Project,
    Run,
    RunEvent,
    RunKind,
    RunStatus,
    Version,
    VersionSource,
    VersionStatus,
    _cut,
    add_version,
)
from app.runs.rules import has_changes

log = logging.getLogger(__name__)

SPEC = "/SPEC.md"


class ProjectBusy(Exception):
    pass


class Report(BaseModel):
    """What the browser saw when it ran a version."""

    result: Literal["ok", "error", "no_signal"]
    error: ErrorInfo | None = None
    app_data: Annotated[str, _cut(4000)] | None = None


class _Failed(Exception):
    """Ends the run as failed with a reason for the user."""


@dataclass
class _Job:
    run_id: str
    project_id: str
    prompt: str
    source: VersionSource
    files: Files = field(default_factory=dict)
    base_version_id: str | None = None
    history: list[tuple[str, str]] = field(default_factory=list)
    repair_count: int = 0
    reply: str = ""
    work_left: float = 0


@dataclass
class _Spending:
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost: Decimal = Decimal(0)


def _version_event(version: Version) -> dict:
    return {"id": version.id, "number": version.number, "source": version.source, "status": version.status}


async def _claim(db: AsyncSession, version_id: str, before: VersionStatus, after: VersionStatus, error=None) -> bool:
    """Moves a version on if it still has the expected status. Of several callers, only one gets True."""
    result = await db.execute(
        update(Version)
        .where(Version.id == version_id, Version.status == before)
        .values(status=after, error=error.model_dump() if error else None)
    )
    return result.rowcount == 1


class RunManager:
    def __init__(
        self,
        run_alex: Callable[..., Awaitable[AlexResult]],
        build: Callable[[Files], Awaitable[BuildResult]],
        run_emma=None,
        verify_timeout: float = 60,
        work_timeout: float = 600,
        concurrency: int = 3,
    ):
        self._run_alex = run_alex
        self._build = build
        self._run_emma = run_emma
        self._verify_timeout = verify_timeout
        self._work_timeout = work_timeout
        self._slots = asyncio.Semaphore(concurrency)
        self._tasks: dict[str, asyncio.Task] = {}
        self._verdicts: dict[str, asyncio.Future[Report]] = {}  # by version id
        self._spending: defaultdict[str, _Spending] = defaultdict(_Spending)

    # Entry points

    async def start(self, project_id: str, kind: RunKind, *, prompt: str = "", session_id: str, ip_hash: str) -> Run:
        run = Run(project_id=project_id, session_id=session_id, kind=kind, prompt=prompt, ip_hash=ip_hash)
        async with session_factory()() as db:
            db.add(run)
            try:
                await db.flush()
            except IntegrityError as error:
                raise ProjectBusy from error
            db.add(Message(project_id=project_id, run_id=run.id, role="user", content=prompt))
            event = await events.add(db, run.id, "status", {"status": RunStatus.queued, "repair_count": 0})
            await db.commit()
        events.publish(event)
        self._tasks[run.id] = asyncio.create_task(self._execute(run))
        return run

    async def stop(self, run_id: str) -> None:
        await self._cancel(run_id)
        await self._finish(run_id, RunStatus.stopped)

    async def report(self, version_id: str, report: Report) -> None:
        """Handles what the browser reported. Late, repeated and unknown reports are ignored."""
        new_status = {
            "ok": VersionStatus.ok,
            "error": VersionStatus.error,
            "no_signal": VersionStatus.unverified,
        }[report.result]
        async with session_factory()() as db:
            for before in (VersionStatus.pending, VersionStatus.unverified):
                if await _claim(db, version_id, before, new_status, report.error):
                    if new_status == VersionStatus.ok:
                        await self._make_current(db, version_id)
                    await db.commit()
                    if (verdict := self._verdicts.get(version_id)) and not verdict.done():
                        verdict.set_result(report)
                    return

    async def recover(self) -> None:
        """Ends runs that were cut off by a restart."""
        async with session_factory()() as db:
            run_ids = list(await db.scalars(select(Run.id).where(Run.status.in_(ACTIVE))))
        for run_id in run_ids:
            await self._finish(run_id, RunStatus.interrupted, "服务重启，任务已中断")

    async def close(self) -> None:
        for run_id in list(self._tasks):
            await self._cancel(run_id)

    async def _cancel(self, run_id: str) -> None:
        if task := self._tasks.get(run_id):
            task.cancel()
            await asyncio.wait([task])

    # One run

    async def _execute(self, run: Run) -> None:
        try:
            await self._work(run)
            await self._finish(run.id, RunStatus.succeeded)
        except _Failed as failure:
            await self._finish(run.id, RunStatus.failed, str(failure))
        except ModelUnavailable:
            await self._finish(run.id, RunStatus.failed, "模型暂时不可用，请稍后再试")
        except Exception:
            log.exception("Run %s crashed", run.id)
            await self._finish(run.id, RunStatus.failed, "内部错误")
        finally:
            self._tasks.pop(run.id, None)

    async def _work(self, run: Run) -> None:
        job = _Job(
            run_id=run.id,
            project_id=run.project_id,
            prompt=run.prompt,
            source=VersionSource.generate,
            work_left=self._work_timeout,
        )
        if run.kind == RunKind.edit:
            job.source = VersionSource.edit
            await self._load_project(job)
        built = await self._develop(job)
        if built is None:
            await self._say(job, "alex", job.reply or "没有需要修改的地方。")
            return
        if not built.ok:
            raise _Failed(built.error)
        report = await self._verify(job, built)
        if report.result == "no_signal":
            await self._finish(run.id, RunStatus.unverified)
        elif report.result == "error":
            raise _Failed(_describe(report.error))
        else:
            await self._say(job, "alex", job.reply)

    async def _load_project(self, job: _Job) -> None:
        """Starts from the current version, or from the latest files if nothing has worked yet."""
        async with session_factory()() as db:
            project = await db.get(Project, job.project_id)
            if project.current_version_id:
                version = await db.get(Version, project.current_version_id)
                job.files, job.base_version_id = version.files, version.id
            else:
                attempt = select(Run).where(Run.project_id == job.project_id, Run.last_files.is_not(None))
                if last := await db.scalar(attempt.order_by(Run.created_at.desc()).limit(1)):
                    job.files, job.base_version_id = last.last_files, last.candidate_version_id
            earlier = select(Message).where(Message.project_id == job.project_id, Message.run_id.is_distinct_from(job.run_id))
            messages = list(await db.scalars(earlier.order_by(Message.id.desc()).limit(HISTORY_LIMIT)))
            job.history = [(m.role, m.content) for m in reversed(messages)]
            await db.execute(update(Run).where(Run.id == job.run_id).values(base_version_id=job.base_version_id))
            await db.commit()

    async def _develop(self, job: _Job) -> BuildResult | None:
        """Writes and builds the code. Returns None if an edit changed nothing, as when the user asked a question."""
        async with self._slots:
            started = time.monotonic()
            try:
                async with asyncio.timeout(job.work_left):
                    await self._set_status(job, RunStatus.working)
                    before = job.files
                    await self._write_code(job)
                    if job.source == VersionSource.edit and not has_changes(before, job.files):
                        return None
                    await self._set_status(job, RunStatus.building, last_files=job.files)
                    return await self._build(job.files)
            except TimeoutError as error:
                raise _Failed("开发超时") from error
            finally:
                job.work_left -= time.monotonic() - started

    async def _write_code(self, job: _Job) -> None:
        async def on_step(action: str, path: str) -> None:
            await events.emit(job.run_id, "step", {"agent": "alex", "action": action, "path": path})

        spec = job.files.get(SPEC)
        source = {path: code for path, code in job.files.items() if path != SPEC}
        mode = "edit" if source else "generate"
        task = AlexTask(mode=mode, prompt=job.prompt, files=source, spec=spec, history=job.history)
        result = await self._run_alex(task, on_step, lambda model, usage: self._spend(job.run_id, model, usage))
        job.files = result.files | ({SPEC: spec} if spec else {})
        job.reply = result.reply

    async def _verify(self, job: _Job, built: BuildResult) -> Report:
        """Creates the version and waits for the browser to run it."""
        async with session_factory()() as db:
            version = await add_version(
                db,
                job.project_id,
                job.source,
                base_version_id=job.base_version_id,
                files=job.files,
                js=built.js,
                css=built.css,
                run_id=job.run_id,
            )
            event = await events.add(db, job.run_id, "version", _version_event(version))
            verdict = self._verdicts[version.id] = asyncio.get_running_loop().create_future()
            await db.commit()
        events.publish(event)
        try:
            await self._set_status(job, RunStatus.verifying, candidate_version_id=version.id)
            try:
                report = await asyncio.wait_for(asyncio.shield(verdict), self._verify_timeout)
            except TimeoutError:
                await self.report(version.id, Report(result="no_signal"))
                report = await verdict  # Ours, or one that arrived at the last moment.
        finally:
            del self._verdicts[version.id]
        async with session_factory()() as db:
            version = await db.get(Version, version.id)
        await events.emit(job.run_id, "version", _version_event(version))
        return report

    # Storage

    async def _set_status(self, job: _Job, status: RunStatus, **values) -> None:
        async with session_factory()() as db:
            await db.execute(update(Run).where(Run.id == job.run_id).values(status=status, **values))
            data = {"status": status, "repair_count": job.repair_count}
            event = await events.add(db, job.run_id, "status", data)
            await db.commit()
        events.publish(event)

    async def _say(self, job: _Job, role: str, content: str) -> None:
        if not content:
            return
        async with session_factory()() as db:
            db.add(Message(project_id=job.project_id, run_id=job.run_id, role=role, content=content))
            event = await events.add(db, job.run_id, "message", {"role": role, "content": content})
            await db.commit()
        events.publish(event)

    async def _make_current(self, db: AsyncSession, version_id: str) -> None:
        version = await db.get(Version, version_id)
        project = await db.get(Project, version.project_id)
        current = await db.get(Version, project.current_version_id) if project.current_version_id else None
        if current is None or current.number < version.number:
            project.current_version_id = version.id

    async def _finish(self, run_id: str, status: RunStatus, reason: str | None = None) -> None:
        """Ends the run once. Later calls do nothing."""
        spent = self._spending.pop(run_id, _Spending())
        async with session_factory()() as db:
            run = await db.get(Run, run_id, with_for_update=True)
            if run is None or run.status not in ACTIVE:
                return
            run.status, run.end_reason = status, reason
            run.model, run.tokens_in, run.tokens_out, run.cost_cny = (
                spent.model,
                spent.tokens_in,
                spent.tokens_out,
                spent.cost,
            )
            new_events: list[RunEvent] = []
            candidate = run.candidate_version_id
            if candidate and await _claim(db, candidate, VersionStatus.pending, VersionStatus.unverified):
                version = await db.get(Version, candidate, populate_existing=True)
                new_events.append(await events.add(db, run_id, "version", _version_event(version)))
            new_events.append(await events.add(db, run_id, "done", {"status": status, "reason": reason}))
            await db.commit()
        events.publish(*new_events)

    def _spend(self, run_id: str, model: str, usage: Usage) -> None:
        spent = self._spending[run_id]
        spent.model = model
        spent.tokens_in += usage.input
        spent.tokens_out += usage.output
        spent.cost += cost_cny(usage, model)


def _describe(error: ErrorInfo | None) -> str:
    if error is None:
        return "应用运行出错"
    return f"{error.name}: {error.message}" if error.name else error.message
