"""Runs a user request from prompt to a verified version. All flow decisions are made here, not by the model."""

import asyncio
import logging
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import events
from app.agents.alex import HISTORY_LIMIT, AlexResult, AlexTask
from app.agents.emma import EmmaResult
from app.agents.llm import ModelUnavailable, Usage
from app.agents.tina import Checklist, TinaResult
from app.agents.trace import tracing
from app.builder import BuildResult, Files
from app.db import session_factory
from app.limits import LimitReached, check_auto_repair, check_limits, check_site_cost, cost_cny, lock_limits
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
from app.runs.rules import MAX_REPAIRS, MAX_TEST_REPAIRS, after_failure, has_changes, initial_repair_count, same_error

log = logging.getLogger(__name__)

SPEC = "/SPEC.md"
TESTS = "/TESTS.json"
OURS = (SPEC, TESTS)  # Kept with each version, but not part of the app.
TINA_TIMEOUT = 240  # The visitor can use the app meanwhile.
BROWSER_TIMEOUT = 30 * 60  # A page in the background does nothing until the visitor returns to it.
# Said for Alex when he finds a failed test wrong. His own reasons can be wrong too; they are in the model calls.
UNCHANGED = "检查后没有修改：应用看起来符合需求，可能是测试写错了。请以实际使用为准。"
USER_MESSAGES = {RunKind.repair: "", RunKind.break_: "", RunKind.retry: "再试一次"}  # Others use the prompt.


class ProjectBusy(Exception):
    pass


class NothingToRetry(Exception):
    pass


class CannotBreak(Exception):
    pass


class Report(BaseModel):
    """What the browser saw when it ran a version."""

    result: Literal["ok", "error", "no_signal"]
    error: ErrorInfo | None = None
    app_data: Annotated[str, _cut(4000)] | None = None


class CheckResult(BaseModel):
    ok: bool
    detail: Annotated[str, _cut(800)] = ""


class CheckReport(BaseModel):
    """What the browser saw when it ran the functional tests of a version, in their order."""

    results: Annotated[list[CheckResult], Field(max_length=20)]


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
    error: ErrorInfo | None = None  # What the next attempt has to fix.
    app_data: str | None = None
    repair_count: int = 0
    reply: str = ""
    work_left: float = 0
    write_tests: bool = False
    spec_changed: bool = False
    test_repairs: int = 0
    accepted: str | None = None  # What to tell the user about the newest version that runs. Set once there is one.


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
        break_app: Callable[[Files, str], Awaitable[Files | None]] | None = None,
        run_emma: Callable[..., Awaitable[EmmaResult]] | None = None,
        run_tina: Callable[..., Awaitable[TinaResult]] | None = None,
        verify_timeout: float = BROWSER_TIMEOUT,
        tests_timeout: float = BROWSER_TIMEOUT,
        work_timeout: float = 600,
        concurrency: int = 3,
    ):
        self._run_alex = run_alex
        self._build = build
        self._break_app = break_app
        self._run_emma = run_emma
        self._run_tina = run_tina
        self._verify_timeout = verify_timeout
        self._tests_timeout = tests_timeout
        self._work_timeout = work_timeout
        self._slots = asyncio.Semaphore(concurrency)
        self._tasks: dict[str, asyncio.Task] = {}
        self._verdicts: dict[str, asyncio.Future[Report]] = {}  # by version id
        self._test_reports: dict[str, asyncio.Future[CheckReport]] = {}  # by version id
        self._spending: defaultdict[str, _Spending] = defaultdict(_Spending)

    # Entry points

    async def start(
        self, project: str | Project, kind: RunKind, *, prompt: str = "", session_id: str, ip_hash: str, **fields
    ) -> Run:
        """Starts a run in a project, given by id, or as a new object that is only stored if the run may start.

        A repair or retry also needs the `last_files` and `last_error` to start from.
        """
        check = check_auto_repair if kind == RunKind.repair else check_limits
        async with session_factory()() as db:
            await lock_limits(db)
            await check(db, session_id, ip_hash, self.in_flight())
            if isinstance(project, Project):
                db.add(project)
                await db.flush()
                project = project.id
            run = Run(project_id=project, session_id=session_id, kind=kind, prompt=prompt, ip_hash=ip_hash, **fields)
            db.add(run)
            try:
                await db.flush()
            except IntegrityError as error:
                raise ProjectBusy from error
            if message := USER_MESSAGES.get(kind, prompt):
                db.add(Message(project_id=project, run_id=run.id, role="user", content=message))
            event = await events.add(
                db, run.id, "status", {"status": RunStatus.queued, "repair_count": run.repair_count or 0}
            )
            await db.commit()
        events.publish(event)
        self._tasks[run.id] = asyncio.create_task(self._execute(run))
        return run

    async def stop(self, run_id: str) -> None:
        await self._cancel(run_id)
        await self._finish(run_id, RunStatus.stopped)

    async def retry(self, project_id: str, *, session_id: str, ip_hash: str) -> Run:
        """Gives the last failed run another set of attempts."""
        async with session_factory()() as db:
            last = await db.scalar(
                select(Run).where(Run.project_id == project_id).order_by(Run.created_at.desc()).limit(1)
            )
        if last and last.status in ACTIVE:
            raise ProjectBusy
        if not last or last.status not in (RunStatus.failed, RunStatus.interrupted) or not last.last_error:
            raise NothingToRetry
        return await self.start(
            project_id,
            RunKind.retry,
            prompt=last.prompt,
            session_id=session_id,
            ip_hash=ip_hash,
            base_version_id=last.candidate_version_id or last.base_version_id,
            last_files=last.last_files,
            last_error=last.last_error,
            app_data=last.app_data,
        )

    async def start_break(self, project_id: str, *, session_id: str, ip_hash: str) -> Run:
        """Damages the current version on purpose, to show how the crash is found and repaired."""
        async with session_factory()() as db:
            if await db.scalar(select(Run.id).where(Run.project_id == project_id, Run.status.in_(ACTIVE))):
                raise ProjectBusy
            project = await db.get(Project, project_id)
            version = project.current_version_id and await db.get(Version, project.current_version_id)
        if not version or not [s async for s in self._broken_files(version.files)]:
            raise CannotBreak
        return await self.start(
            project_id,
            RunKind.break_,
            session_id=session_id,
            ip_hash=ip_hash,
            base_version_id=version.id,
            last_files=version.files,
        )

    async def _broken_files(self, files: Files) -> AsyncIterator[Files]:
        for strategy in ("hook", "throw"):
            if broken := await self._break_app(files, strategy):
                yield broken

    async def report(self, version_id: str, report: Report, ip_hash: str = "") -> None:
        """Handles what the browser reported. Late, repeated and unknown reports are ignored."""
        new_status = {
            "ok": VersionStatus.ok,
            "error": VersionStatus.error,
            "no_signal": VersionStatus.unverified,
        }[report.result]
        error = (report.error or ErrorInfo(kind="runtime", message="未知错误")) if report.result == "error" else None
        async with session_factory()() as db:
            for before in (VersionStatus.pending, VersionStatus.unverified):
                if await _claim(db, version_id, before, new_status, error):
                    if new_status == VersionStatus.ok:
                        await self._make_current(db, version_id)
                    await db.commit()
                    break
            else:
                before = VersionStatus.ok
        if verdict := self._verdicts.get(version_id):
            if not verdict.done():
                verdict.set_result(report)
        elif error and before != VersionStatus.pending:
            await self._repair_finished_version(version_id, before, error, report.app_data, ip_hash)

    def report_tests(self, version_id: str, report: CheckReport) -> None:
        """Handles the results of the functional tests. Late, repeated and unknown reports are ignored."""
        waiting = self._test_reports.get(version_id)
        if waiting and not waiting.done():
            waiting.set_result(report)

    async def _repair_finished_version(
        self, version_id: str, status: VersionStatus, error: ErrorInfo, app_data: str | None, ip_hash: str
    ) -> None:
        """Starts a repair for a version that crashed after its own run had ended."""
        async with session_factory()() as db:
            version = await db.get(Version, version_id)
            project = version and await db.get(Project, version.project_id)
            if not project or project.is_example:
                return
            if status == VersionStatus.ok and project.current_version_id != version_id:
                return
            if await self._was_tried(db, version_id, error):
                return
            producing = await db.get(Run, version.run_id) if version.run_id else None
            fixed = ErrorInfo(**producing.last_error) if producing and producing.last_error else None
        try:
            await self.start(
                project.id,
                RunKind.repair,
                session_id=project.session_id,
                ip_hash=ip_hash,
                repair_count=initial_repair_count(status, producing, fixed, error),
                base_version_id=version.id,
                last_files=version.files,
                last_error=error.model_dump(),
                app_data=app_data,
            )
        except ProjectBusy:
            pass  # The active run will replace this version anyway.

    async def _was_tried(self, db: AsyncSession, version_id: str, error: ErrorInfo) -> bool:
        """Whether this crash of this version already had its automatic repair."""
        rows = await db.scalars(
            select(RunEvent.data)
            .join(Run, Run.id == RunEvent.run_id)
            .where(Run.kind == RunKind.repair, Run.base_version_id == version_id, RunEvent.type == "error")
        )
        return any(same_error(ErrorInfo(**data), error) for data in rows)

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
            repair_count=run.repair_count,
            work_left=self._work_timeout,
            write_tests=run.kind in (RunKind.generate, RunKind.edit, RunKind.retry),
        )
        if run.kind == RunKind.edit:
            job.source = VersionSource.edit
            await self._load_project(job)
        elif run.kind in (RunKind.repair, RunKind.retry):
            job.files, job.base_version_id = run.last_files, run.base_version_id
            job.spec_changed = await self._tests_are_old(job)
            await self._next_attempt(job, ErrorInfo(**run.last_error), run.app_data)
        elif run.kind == RunKind.break_:
            job.source, job.base_version_id = VersionSource.break_, run.base_version_id
            if not await self._break(job, run.last_files):
                return

        try:
            if not await self._attempts(job):
                return
        except (_Failed, ModelUnavailable) as error:
            # An app that runs is worth more than one more repair of its tests.
            if job.accepted is None:
                raise
            log.warning("Run %s keeps the last version that runs: %s", run.id, error)

        reply = job.accepted
        if run.kind == RunKind.repair:
            # Only loading was checked, not what the user did when it crashed.
            reply = f"{reply}\n\n已修复，请重试刚才的操作。".strip()
        await self._say(job, "alex", reply)

    async def _attempts(self, job: _Job) -> bool:
        """Develops and repairs until a version is accepted. Returns False if there is nothing more to say."""
        while True:
            built = await self._develop(job)
            if built is None and job.error is None:
                await self._say(job, "alex", job.reply or "没有需要修改的地方。")
                return False
            if built is None and job.error.kind == "test":
                # Alex found the app right and the test wrong. Only a retry starts with a failed test and has no reply yet.
                job.accepted = f"{job.accepted}\n\n{UNCHANGED}" if job.accepted else UNCHANGED
                return True
            if built is None:  # The repair changed nothing, so the error is still there.
                await self._next_attempt(job, job.error, job.app_data)
                continue
            if not built.ok:
                await self._next_attempt(job, _build_error(built.error), None)
                continue
            report = await self._verify(job, built)
            if report.result == "no_signal":
                await self._finish(job.run_id, RunStatus.unverified)
                return False
            if report.result == "error":
                await self._next_attempt(job, report.error or ErrorInfo(kind="runtime"), report.app_data)
                continue
            failed = await self._test(job)
            job.accepted = _with_failures(job.reply, failed)
            if not failed or job.test_repairs >= MAX_TEST_REPAIRS or job.repair_count >= MAX_REPAIRS:
                return True
            job.test_repairs += 1
            await self._next_attempt(job, _test_error(failed), None)

    async def _break(self, job: _Job, files: Files) -> bool:
        """Runs a damaged version until one crashes. Returns False if the run is already over."""
        base = job.base_version_id
        async for broken in self._broken_files(files):
            job.files, job.base_version_id = broken, base
            built = await self._develop(job, write=False)
            if not built.ok:
                continue
            report = await self._verify(job, built)
            if report.result == "error":
                await self._next_attempt(job, report.error or ErrorInfo(kind="runtime"), report.app_data)
                return True
            if report.result == "no_signal":
                await self._finish(job.run_id, RunStatus.unverified)
                return False
        raise _Failed("这个应用暂时没法弄坏" + await self._still_current(job))

    async def _still_current(self, job: _Job) -> str:
        async with session_factory()() as db:
            number = await db.scalar(
                select(Version.number).join(Project, Project.current_version_id == Version.id)
                .where(Project.id == job.project_id)
            )
        return f"，当前仍是版本 {number}" if number else ""

    async def _next_attempt(self, job: _Job, error: ErrorInfo, app_data: str | None) -> None:
        """Records the error and prepares its repair, or ends the run if there have been too many."""
        async with session_factory()() as db:
            values = {"last_files": job.files, "last_error": error.model_dump(), "app_data": app_data}
            await db.execute(update(Run).where(Run.id == job.run_id).values(**values))
            data = {"kind": error.kind, "name": error.name, "message": error.message}
            event = await events.add(db, job.run_id, "error", data)
            await db.commit()
        events.publish(event)
        if after_failure(job.repair_count) == "fail":
            raise _Failed(f"修了 {MAX_REPAIRS} 次仍有问题" + await self._still_current(job))
        job.repair_count += 1
        job.source, job.error, job.app_data = VersionSource.repair, error, app_data

    async def _check_budget(self, job: _Job) -> None:
        """The run may have waited for long, or be on its third repair."""
        try:
            async with session_factory()() as db:
                await check_site_cost(db, self.in_flight())
        except LimitReached as error:
            raise _Failed(str(error) + await self._still_current(job)) from error

    async def _tests_are_old(self, job: _Job) -> bool:
        """An edit may have failed after Emma changed the spec, but before Tina could update the tests."""
        async with session_factory()() as db:
            project = await db.get(Project, job.project_id)
            current = await db.get(Version, project.current_version_id) if project.current_version_id else None
        if current is None:
            return False
        return current.files.get(TESTS) == job.files.get(TESTS) and current.files.get(SPEC) != job.files.get(SPEC)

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

    async def _develop(self, job: _Job, write: bool = True) -> BuildResult | None:
        """Writes and builds the code. Returns None if nothing changed, as when the user asked a question."""
        async with self._slots:
            if write:
                await self._check_budget(job)
            started = time.monotonic()
            try:
                async with asyncio.timeout(job.work_left):
                    if write:
                        await self._set_status(job, RunStatus.working)
                        if self._run_emma and not job.error:
                            await self._write_spec(job)
                        before = job.files
                        await self._write_code(job)
                        if job.source != VersionSource.generate and not has_changes(before, job.files):
                            return None
                    await self._set_status(job, RunStatus.building, last_files=job.files)
                    # Damaged code has type errors, but it has to reach the browser to crash there.
                    return await self._build(job.files, types=write)
            except TimeoutError as error:
                raise _Failed("开发超时") from error
            finally:
                job.work_left -= time.monotonic() - started

    async def _write_spec(self, job: _Job) -> None:
        async def step(action: str, **data) -> None:
            await events.emit(job.run_id, "step", {"agent": "emma", "action": action, "path": SPEC, **data})

        await step("start")
        try:
            with tracing(job.run_id, "emma"):
                result = await self._run_emma(
                    job.prompt, job.files.get(SPEC), job.history, lambda model, usage: self._spend(job.run_id, model, usage)
                )
        except ModelUnavailable:
            await step("failed")  # Alex can still work from the request itself.
            return
        if result.spec is None:
            await step("unchanged")
        else:
            job.files, job.spec_changed = job.files | {SPEC: result.spec}, True
            await step("spec", content=result.spec)  # The page shows it while Alex is still working.

    async def _write_code(self, job: _Job) -> None:
        async def on_step(action: str, path: str) -> None:
            await events.emit(job.run_id, "step", {"agent": "alex", "action": action, "path": path})

        spec = job.files.get(SPEC)
        source = {path: code for path, code in job.files.items() if path not in OURS}
        task = AlexTask(
            mode="repair" if job.error else "edit" if source else "generate",
            prompt=job.prompt,
            files=source,
            spec=spec,
            history=job.history,
            error=_describe(job.error) if job.error else None,
            app_data=job.app_data,
            failed_tests=job.error is not None and job.error.kind == "test",
        )
        with tracing(job.run_id, "alex"):
            result = await self._run_alex(task, on_step, lambda model, usage: self._spend(job.run_id, model, usage))
        job.files = result.files | {path: job.files[path] for path in OURS if path in job.files}
        job.reply = result.reply

    async def _write_tests(self, job: _Job) -> None:
        """Turns the spec into functional tests. This takes a while, so it waits until the visitor can use the app.

        Repairs keep the tests they have to pass. An edit that leaves the spec alone keeps them too, as a regression test.
        """
        spec, current = job.files.get(SPEC), job.files.get(TESTS)
        if not (self._run_tina and job.write_tests and spec) or (current and not job.spec_changed):
            return

        async def step(action: str) -> None:
            await events.emit(job.run_id, "step", {"agent": "tina", "action": action, "path": TESTS})

        await step("start")
        source = {path: code for path, code in job.files.items() if path not in OURS}
        try:
            async with self._slots, asyncio.timeout(TINA_TIMEOUT):
                with tracing(job.run_id, "tina"):
                    result = await self._run_tina(
                        spec, source, current, lambda model, usage: self._spend(job.run_id, model, usage), job.prompt
                    )
        except (ModelUnavailable, TimeoutError):
            result = None
        job.spec_changed = False
        if result is None or result.checklist is None:
            # Tests of an older spec would report failures that are none.
            job.files = {path: code for path, code in job.files.items() if path != TESTS}
        else:
            job.files = job.files | {TESTS: result.checklist.model_dump_json(exclude_defaults=True)}
        async with session_factory()() as db:
            await db.execute(update(Version).where(Version.id == job.base_version_id).values(files=job.files))
            await db.commit()
        await step("tests" if TESTS in job.files else "failed")

    async def _test(self, job: _Job) -> list[tuple[str, str]]:
        """Has the browser run the functional tests of the version it just verified. Returns name and detail of failures."""
        await self._write_tests(job)
        checklist = _checklist(job.files)
        if checklist is None or not (checklist.checks or checklist.manual):
            return []
        version_id, names = job.base_version_id, [check.name for check in checklist.checks]
        report = None
        if names:
            waiting = self._test_reports[version_id] = asyncio.get_running_loop().create_future()
            try:
                await events.emit(job.run_id, "tests", {"state": "start", "version_id": version_id, "count": len(names)})
                report = await asyncio.wait_for(waiting, self._tests_timeout)
            except TimeoutError:
                pass  # The page was closed or stayed in the background.
            finally:
                del self._test_reports[version_id]
        if report and len(report.results) != len(names):
            report = None
        results = [
            {"name": name, "ok": result.ok, "detail": result.detail}
            for name, result in zip(names, report.results if report else [])
        ]
        data = {"state": "done", "version_id": version_id, "count": len(names), "results": results}
        await events.emit(job.run_id, "tests", data | {"manual": checklist.manual})
        return [(r["name"], r["detail"]) for r in results if not r["ok"]]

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
        job.base_version_id = version.id  # A repair would start from here.
        await events.emit(job.run_id, "version", _version_event(version))
        return report

    # Storage

    async def _set_status(self, job: _Job, status: RunStatus, **values) -> None:
        async with session_factory()() as db:
            await db.execute(update(Run).where(Run.id == job.run_id).values(status=status, repair_count=job.repair_count, **values))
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
        if version.source == VersionSource.break_:
            return
        project = await db.get(Project, version.project_id)
        current = await db.get(Version, project.current_version_id) if project.current_version_id else None
        if current is None or current.number < version.number:
            project.current_version_id = version.id

    async def _finish(self, run_id: str, status: RunStatus, reason: str | None = None) -> None:
        """Ends the run once. Later calls do nothing."""
        spent = self._spending.get(run_id, _Spending())
        async with session_factory()() as db:
            run = await db.get(Run, run_id, with_for_update=True)
            if run is None or run.status not in ACTIVE:
                self._spending.pop(run_id, None)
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
        self._spending.pop(run_id, None)  # Only now, so that a cancelled attempt to finish loses nothing.
        events.publish(*new_events)

    def in_flight(self) -> Decimal:
        """What the unfinished runs have cost so far."""
        return sum((s.cost for s in self._spending.values()), Decimal(0))

    def _spend(self, run_id: str, model: str, usage: Usage) -> None:
        spent = self._spending[run_id]
        spent.model = model
        spent.tokens_in += usage.input
        spent.tokens_out += usage.output
        spent.cost += cost_cny(usage, model)


def _build_error(output: str) -> ErrorInfo:
    return ErrorInfo(kind="build", name="打包失败", message=output, stack=output)


def _checklist(files: Files) -> Checklist | None:
    try:
        return Checklist.model_validate_json(files[TESTS]) if TESTS in files else None
    except ValidationError:
        return None


def _test_error(failed: list[tuple[str, str]]) -> ErrorInfo:
    text = "\n".join(f"- {name}：{detail}" for name, detail in failed)
    return ErrorInfo(kind="test", name="功能测试没有通过", message=text, stack=text)


def _with_failures(reply: str, failed: list[tuple[str, str]]) -> str:
    if not failed:
        return reply
    names = "\n".join(f"- {name}" for name, _ in failed)
    return f"{reply}\n\n应用可以使用，但这些功能没有通过自动测试，请留意：\n{names}".strip()


def _describe(error: ErrorInfo) -> str:
    """The error as Alex sees it. A stack usually repeats the message."""
    title = f"{error.name}: {error.message}" if error.name else error.message
    return error.stack if error.message and error.message in error.stack else f"{title}\n{error.stack}".strip()
