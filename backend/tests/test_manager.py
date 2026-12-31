import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.agents.emma import EmmaResult
from app.agents.llm import ModelUnavailable, Usage
from app.db import session_factory
from app.limits import LimitReached
from app.models import ErrorInfo, Message, Project, Run, RunKind, RunStatus, Version, VersionSource, VersionStatus, add_version
from app.runs.manager import CannotBreak, ProjectBusy, Report, RunManager
from tests.helpers import APP, FINISHED, FakeAlex, current_of, events_of, fake_build, get, starter, until, versions_of

OK = Report(result="ok")


def crash(message="x is undefined", name="TypeError"):
    return Report(result="error", error=ErrorInfo(kind="runtime", name=name, message=message, stack="at App"))


@pytest_asyncio.fixture
async def make(db):
    managers = []

    def _make(*script, **options):
        alex = FakeAlex(*(script or (APP,)))
        manager = RunManager(run_alex=alex, build=fake_build, **options)
        manager.alex = alex
        managers.append(manager)
        return manager

    yield _make
    for manager in managers:
        await manager.close()


async def verifying(run):
    return (await until(run.id, RunStatus.verifying)).candidate_version_id


async def test_generate_then_ok(make, project, db):
    manager = make()
    run = await starter(manager, project)()
    version_id = await verifying(run)
    assert await current_of(project.id) is None

    await manager.report(version_id, OK)
    done = await until(run.id, RunStatus.succeeded)
    assert done.cost_cny == 2
    version = await get(Version, version_id)
    assert (version.number, version.status, version.source, version.run_id) == (1, "ok", "generate", run.id)
    assert (version.files, version.js) == (APP, "js:" + APP["/src/App.tsx"])
    assert await current_of(project.id) == version_id

    events = await events_of(run.id)
    assert [d["status"] for t, d in events if t == "status"] == ["queued", "working", "building", "verifying"]
    assert ("step", {"agent": "alex", "action": "write", "path": "/src/App.tsx"}) in events
    assert ("message", {"role": "alex", "content": "回复1"}) in events
    assert [d["status"] for t, d in events if t == "version"] == ["pending", "ok"]
    assert events[-1] == ("done", {"status": "succeeded", "reason": None})
    messages = (await db.execute(select(Message.role, Message.content).order_by(Message.id))).all()
    assert [tuple(m) for m in messages] == [("user", "做一个应用"), ("alex", "回复1")]


async def test_missing_app_repairs(make, project):
    manager = make({}, APP)
    run = await starter(manager, project)()
    await manager.report(await verifying(run), OK)
    done = await until(run.id, *FINISHED)
    assert (done.status, done.repair_count) == (RunStatus.succeeded, 1)
    task = manager.alex.tasks[1]
    assert (task.mode, task.prompt) == ("repair", "做一个应用")
    assert "缺少 /src/App.tsx" in task.error


async def test_verify_timeout(make, project):
    run = await starter(make(verify_timeout=0.05), project)()
    done = await until(run.id, *FINISHED)
    assert done.status == RunStatus.unverified
    assert (await versions_of(project.id))[0].status == VersionStatus.unverified
    assert await current_of(project.id) is None


async def test_no_signal(make, project):
    manager = make()
    run = await starter(manager, project)()
    await manager.report(await verifying(run), Report(result="no_signal"))
    assert (await until(run.id, *FINISHED)).status == RunStatus.unverified
    assert (await versions_of(project.id))[0].status == VersionStatus.unverified


async def test_unverified_then_ok(make, project):
    manager = make(verify_timeout=0.05)
    run = await starter(manager, project)()
    version_id = (await until(run.id, RunStatus.unverified)).candidate_version_id
    await manager.report(version_id, OK)
    assert (await get(Version, version_id)).status == VersionStatus.ok
    assert await current_of(project.id) == version_id


async def test_unverified_ok_does_not_replace_newer_version(make, project, db):
    manager = make()
    old = await add_version(db, project.id, VersionSource.generate, status="unverified", files=APP, js="", css="")
    new = await add_version(db, project.id, VersionSource.edit, status="ok", files=APP, js="", css="")
    project.current_version_id = new.id
    await db.commit()
    await manager.report(old.id, OK)
    assert (await get(Version, old.id)).status == VersionStatus.ok
    assert await current_of(project.id) == new.id


async def test_duplicate_reports(make, project):
    manager = make()
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await asyncio.gather(manager.report(version_id, OK), manager.report(version_id, OK))
    await until(run.id, RunStatus.succeeded)
    assert [t for t, _ in await events_of(run.id)].count("done") == 1


async def test_stale_report_ignored(make, project, db):
    manager = make()
    old = await add_version(db, project.id, VersionSource.generate, status="ok", files=APP, js="", css="")
    await db.commit()
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await manager.report(old.id, crash())
    await manager.report("missing", crash())
    assert (await get(Version, old.id)).status == VersionStatus.ok
    assert (await get(Version, version_id)).status == VersionStatus.pending
    assert (await get(Run, run.id)).status == RunStatus.verifying


async def hang():
    await asyncio.sleep(30)


async def test_stop_while_working(make, project):
    manager = make(hang)
    run = await starter(manager, project)()
    await until(run.id, RunStatus.working)
    await manager.stop(run.id)
    assert (await get(Run, run.id)).status == RunStatus.stopped
    events = await events_of(run.id)
    assert events[-1] == ("done", {"status": "stopped", "reason": None})
    await asyncio.sleep(0.05)
    await manager.stop(run.id)
    assert await events_of(run.id) == events
    assert (await starter(manager, project)()).status == RunStatus.queued


async def test_stop_while_verifying(make, project):
    manager = make()
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await manager.stop(run.id)
    assert (await get(Run, run.id)).status == RunStatus.stopped
    assert (await get(Version, version_id)).status == VersionStatus.unverified
    assert await current_of(project.id) is None


async def test_busy(make, project, db):
    manager = make(hang)
    await starter(manager, project)()
    with pytest.raises(ProjectBusy):
        await starter(manager, project)(prompt="第二次")
    assert await db.scalar(select(func.count()).select_from(Message)) == 1


async def test_work_timeout(make, project):
    run = await starter(make(hang, work_timeout=0.05), project)()
    done = await until(run.id, *FINISHED)
    assert (done.status, done.end_reason) == (RunStatus.failed, "开发超时")


async def test_waiting_for_browser_is_not_work_time(make, project):
    manager = make(work_timeout=0.5)
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await asyncio.sleep(0.6)
    await manager.report(version_id, OK)
    assert (await until(run.id, *FINISHED)).status == RunStatus.succeeded


@pytest.mark.parametrize(
    ("error", "reason"), [(ModelUnavailable(), "模型暂时不可用，请稍后再试"), (ValueError("secret"), "内部错误")]
)
async def test_model_unavailable(make, project, error, reason):
    run = await starter(make(error), project)()
    done = await until(run.id, *FINISHED)
    assert (done.status, done.end_reason) == (RunStatus.failed, reason)


async def test_recover(make, project):
    before = make()
    run = await starter(before, project)()
    version_id = await verifying(run)
    await before.close()
    await make().recover()
    assert (await get(Run, run.id)).status == RunStatus.interrupted
    assert (await get(Version, version_id)).status == VersionStatus.unverified
    assert (await events_of(run.id))[-1][0] == "done"


async def test_queue(make, project, db):
    release = asyncio.Event()

    async def first():
        await release.wait()
        return APP

    other = Project(session_id=project.session_id, title="二")
    db.add(other)
    await db.commit()
    manager = make(first, APP, concurrency=1)
    run1 = await starter(manager, project)()
    await until(run1.id, RunStatus.working)
    run2 = await starter(manager, project)(to=other)
    await asyncio.sleep(0.05)
    assert (await get(Run, run2.id)).status == RunStatus.queued
    release.set()
    await until(run1.id, RunStatus.verifying)
    await until(run2.id, RunStatus.verifying)


NEW = {"/src/App.tsx": "export default () => 1"}


async def generated(manager, project):
    """Runs a first generation to a verified version and returns its id."""
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await manager.report(version_id, OK)
    await until(run.id, RunStatus.succeeded)
    return version_id


async def test_edit_starts_from_current_version(make, project, db):
    manager = make(APP, NEW)
    first = await generated(manager, project)
    db.add_all(Message(project_id=project.id, role="user", content=f"旧消息{i}") for i in range(12))
    await db.commit()

    run = await starter(manager, project)(RunKind.edit, "加一个按钮")
    second = await verifying(run)
    task = manager.alex.tasks[1]
    assert (task.mode, task.prompt, task.files) == ("edit", "加一个按钮", APP)
    assert task.history == [("user", f"旧消息{i}") for i in range(2, 12)]

    version = await get(Version, second)
    assert (version.number, version.source, version.base_version_id) == (2, "edit", first)
    assert (await get(Run, run.id)).base_version_id == first
    await manager.report(second, OK)
    await until(run.id, RunStatus.succeeded)
    assert await current_of(project.id) == second


@pytest.mark.parametrize("ending", ["error", "no_signal", "stop"])
async def test_edit_keeps_current_until_ok(make, project, ending):
    manager = make(APP, NEW)  # Alex repeats itself, so the crash is never repaired.
    first = await generated(manager, project)
    run = await starter(manager, project)(RunKind.edit, "改坏")
    second = await verifying(run)
    assert await current_of(project.id) == first
    if ending == "stop":
        await manager.stop(run.id)
    else:
        await manager.report(second, crash() if ending == "error" else Report(result="no_signal"))
    await until(run.id, *FINISHED)
    assert await current_of(project.id) == first


async def test_question_makes_no_version(make, project):
    manager = make(APP)
    first = await generated(manager, project)
    run = await starter(manager, project)(RunKind.edit, "怎么加速？")
    done = await until(run.id, *FINISHED)
    assert (done.status, done.last_files) == (RunStatus.succeeded, None)
    assert [v.id for v in await versions_of(project.id)] == [first]
    events = await events_of(run.id)
    assert ("message", {"role": "alex", "content": "回复2"}) in events
    assert "building" not in [d.get("status") for _, d in events]


async def test_edit_without_ok_version(make, project):
    manager = make(APP, APP, APP, APP, NEW)
    run = await starter(manager, project)()
    broken = await verifying(run)
    await manager.report(broken, crash())
    await until(run.id, RunStatus.failed)

    run = await starter(manager, project)(RunKind.edit, "修一下")
    version = await get(Version, await verifying(run))
    assert manager.alex.tasks[4].files == APP
    assert version.base_version_id == broken


async def test_edit_after_a_failed_build_starts_from_its_files(make, project):
    bad = {"/src/App.tsx": "BAD"}
    manager = make(bad, bad, bad, bad, NEW)
    run = await starter(manager, project)()
    await until(run.id, RunStatus.failed)
    run = await starter(manager, project)(RunKind.edit, "修一下")
    assert (await get(Version, await verifying(run))).base_version_id is None
    assert (manager.alex.tasks[4].mode, manager.alex.tasks[4].files) == ("edit", bad)


async def test_edit_with_nothing_to_edit_generates_from_the_conversation(make, project):
    manager = make(ModelUnavailable(), APP)
    run = await starter(manager, project)(prompt="做一个番茄钟")
    await until(run.id, RunStatus.failed)
    run = await starter(manager, project)(RunKind.edit, "再试一次")
    await verifying(run)
    task = manager.alex.tasks[1]
    assert (task.mode, task.files, task.history) == ("generate", {}, [("user", "做一个番茄钟")])


def app(code):
    return {"/src/App.tsx": code}


async def runs_of(project_id) -> list[Run]:
    async with session_factory()() as db:
        return list(await db.scalars(select(Run).where(Run.project_id == project_id).order_by(Run.created_at)))


async def next_version(run, after):
    """Waits until the run has a newer version than `after` waiting for the browser."""
    async with asyncio.timeout(3):
        while True:
            current = await get(Run, run.id)
            if current.status == RunStatus.verifying and current.candidate_version_id != after:
                return current.candidate_version_id
            await asyncio.sleep(0.005)


async def test_build_failure_repairs(make, project):
    manager = make(app("BAD 1"), APP)
    run = await starter(manager, project)()
    await manager.report(await verifying(run), OK)
    done = await until(run.id, RunStatus.succeeded)
    assert done.repair_count == 1
    task = manager.alex.tasks[1]
    assert (task.mode, task.files) == ("repair", app("BAD 1"))
    assert "语法错误：BAD 1" in task.error
    assert [(v.number, v.source, v.status) for v in await versions_of(project.id)] == [(1, "repair", "ok")]
    errors = [d for t, d in await events_of(run.id) if t == "error"]
    assert [(e["kind"], "BAD 1" in e["message"]) for e in errors] == [("build", True)]


async def test_runtime_error_repairs(make, project):
    manager = make(APP, NEW)
    run = await starter(manager, project)()
    first = await verifying(run)
    await manager.report(first, crash().model_copy(update={"app_data": '{"best":"1"}'}))
    second = await next_version(run, first)
    assert (await get(Run, run.id)).repair_count == 1
    task = manager.alex.tasks[1]
    assert (task.mode, task.files, task.app_data) == ("repair", APP, '{"best":"1"}')
    assert "TypeError: x is undefined" in task.error and "at App" in task.error

    await manager.report(second, OK)
    await until(run.id, RunStatus.succeeded)
    versions = await versions_of(project.id)
    assert [(v.source, v.status, v.base_version_id) for v in versions] == [
        ("generate", "error", None),
        ("repair", "ok", first),
    ]
    assert await current_of(project.id) == second


async def test_build_and_runtime_share_budget(make, project):
    manager = make(APP, app("BAD"), app("1"), app("2"), app("3"))
    current = await generated(manager, project)
    run = await starter(manager, project)(RunKind.edit, "改一下")
    version_id = current
    for _ in range(3):
        version_id = await next_version(run, version_id)
        await manager.report(version_id, crash())
    done = await until(run.id, *FINISHED)
    assert (done.status, done.repair_count) == (RunStatus.failed, 3)
    assert done.end_reason == "修了 3 次仍有问题，当前仍是版本 1"
    assert len(manager.alex.tasks) == 1 + 4
    assert await current_of(project.id) == current


async def test_crash_after_ok_starts_repair(make, project):
    manager = make(APP, NEW)
    first = await generated(manager, project)
    await manager.report(first, crash())
    run = (await runs_of(project.id))[1]
    second = await next_version(run, first)
    assert (run.kind, run.base_version_id, run.session_id) == ("repair", first, project.session_id)
    await manager.report(first, crash("another"))  # Ignored, a run is active.
    assert (await get(Version, first)).status == VersionStatus.ok
    assert await current_of(project.id) == first

    await manager.report(second, OK)
    done = await until(run.id, RunStatus.succeeded)
    assert done.repair_count == 1
    assert await current_of(project.id) == second
    assert len(await runs_of(project.id)) == 2
    replies = [d["content"] for t, d in await events_of(run.id) if t == "message"]
    assert replies == ["回复2\n\n已修复，请重试刚才的操作。"]


@pytest.mark.parametrize(("message", "count"), [("x is undefined", 2), ("other", 1)])
async def test_same_error_after_repair_continues_count(make, project, message, count):
    manager = make(APP, app("1"), app("2"))
    first = await generated(manager, project)
    await manager.report(first, crash())
    run = (await runs_of(project.id))[1]
    second = await next_version(run, first)
    await manager.report(second, OK)
    await until(run.id, RunStatus.succeeded)

    await manager.report(second, crash(message))
    run = (await runs_of(project.id))[2]
    await next_version(run, second)
    assert (await get(Run, run.id)).repair_count == count


async def test_unverified_error_inherits_count(make, project):
    manager = make(APP, app("1"), app("2"))
    run = await starter(manager, project)()
    first = await verifying(run)
    await manager.report(first, crash())
    second = await next_version(run, first)
    await manager.report(second, Report(result="no_signal"))
    await until(run.id, RunStatus.unverified)

    await manager.report(second, crash())
    assert (await get(Version, second)).status == VersionStatus.error
    repair = (await runs_of(project.id))[1]
    await next_version(repair, second)
    assert (await get(Run, repair.id)).repair_count == 2


async def test_interaction_repair_failure_keeps_current(make, project):
    manager = make(APP)  # Alex changes nothing, which must not count as a repair.
    first = await generated(manager, project)
    await manager.report(first, crash())
    run = (await runs_of(project.id))[1]
    done = await until(run.id, *FINISHED)
    assert (done.status, done.repair_count) == (RunStatus.failed, 3)
    assert await current_of(project.id) == first
    assert len(await versions_of(project.id)) == 1

    await manager.report(first, crash())  # The same crash again does not spend more on it.
    assert len(await runs_of(project.id)) == 2
    await manager.report(first, crash("another"))
    assert len(await runs_of(project.id)) == 3


async def test_crash_of_an_old_version_is_ignored(make, project):
    manager = make(APP, NEW)
    first = await generated(manager, project)
    run = await starter(manager, project)(RunKind.edit, "改一下")
    await manager.report(await verifying(run), OK)
    await until(run.id, RunStatus.succeeded)
    await manager.report(first, crash())
    assert len(await runs_of(project.id)) == 2


async def test_retry_starts_from_the_last_failure(make, project):
    manager = make(APP, app("1"), app("2"), app("3"), app("4"))
    run = await starter(manager, project)()
    version_id = None
    for i in range(4):
        version_id = await next_version(run, version_id)
        await manager.report(version_id, crash(f"error {i}"))
    await until(run.id, RunStatus.failed)

    retry = await manager.retry(project.id, session_id=project.session_id, ip_hash="ip")
    fixed = await next_version(retry, None)
    task = manager.alex.tasks[4]
    assert (task.mode, task.files, task.prompt) == ("repair", app("3"), "做一个应用")
    assert "error 3" in task.error
    assert (await get(Version, fixed)).base_version_id == version_id
    await manager.report(fixed, OK)
    done = await until(retry.id, *FINISHED)
    assert (done.kind, done.status, done.repair_count) == ("retry", RunStatus.succeeded, 1)


def breaker(hook="HOOK", throw="THROW"):
    async def break_app(files, strategy):
        code = {"hook": hook, "throw": throw}[strategy]
        return files | app(code) if code else None

    return break_app


async def start_break(manager, project):
    return await manager.start_break(project.id, session_id=project.session_id, ip_hash="ip")


async def test_break_creates_marked_version(make, project, db):
    manager = make(APP, NEW, break_app=breaker())
    first = await generated(manager, project)
    run = await start_break(manager, project)
    broken = await verifying(run)
    assert len(manager.alex.tasks) == 1
    version = await get(Version, broken)
    assert (version.source, version.files, version.base_version_id) == ("break", app("HOOK"), first)

    await manager.report(broken, crash("useState is not defined", "ReferenceError"))
    fixed = await next_version(run, broken)
    assert await current_of(project.id) == first
    await manager.report(fixed, OK)
    done = await until(run.id, *FINISHED)
    assert (done.kind, done.status, done.repair_count) == ("break", RunStatus.succeeded, 1)
    assert [v.source for v in await versions_of(project.id)] == ["generate", "break", "repair"]
    assert await current_of(project.id) == fixed


async def test_alex_is_not_told(make, project, db):
    manager = make(APP, NEW, break_app=breaker())
    await generated(manager, project)
    run = await start_break(manager, project)
    broken = await verifying(run)
    await manager.report(broken, crash())
    await manager.report(await next_version(run, broken), OK)
    await until(run.id, RunStatus.succeeded)
    run = await starter(manager, project)(RunKind.edit, "加一个按钮")
    await until(run.id, *FINISHED)
    for task in manager.alex.tasks:
        assert not any(word in repr(task) for word in ("弄坏", "人为", "故意", "break"))


async def test_break_falls_back_to_throw(make, project):
    manager = make(APP, NEW, break_app=breaker())
    first = await generated(manager, project)
    run = await start_break(manager, project)
    hook = await verifying(run)
    await manager.report(hook, OK)
    throw = await next_version(run, hook)
    assert await current_of(project.id) == first
    assert (await get(Version, throw)).files == app("THROW")
    assert (await get(Version, throw)).base_version_id == first
    await manager.report(throw, OK)
    done = await until(run.id, *FINISHED)
    assert (done.status, done.end_reason) == (RunStatus.failed, "这个应用暂时没法弄坏，当前仍是版本 1")
    assert await current_of(project.id) == first


async def test_break_only_when_ok(make, project):
    manager = make(break_app=breaker())
    with pytest.raises(CannotBreak):
        await start_break(manager, project)
    run = await starter(manager, project)()
    version_id = await verifying(run)
    with pytest.raises(ProjectBusy):
        await start_break(manager, project)
    await manager.report(version_id, OK)
    await until(run.id, RunStatus.succeeded)
    await start_break(manager, project)


async def test_break_without_a_usable_strategy(make, project):
    manager = make(break_app=breaker(None, None))
    await generated(manager, project)
    with pytest.raises(CannotBreak):
        await start_break(manager, project)
    assert len(await runs_of(project.id)) == 1


class FakeEmma:
    """Each call takes the next scripted spec, None for "no change", or an exception."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = []

    async def __call__(self, prompt, spec, history, on_usage):
        self.calls.append((prompt, spec, history))
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        on_usage("kimi-k3.2-flash", Usage(1_000_000, 0, 0))
        return EmmaResult(step, Usage())


async def emma_steps(run_id):
    return [(d["action"], d.get("content")) for t, d in await events_of(run_id) if t == "step" and d["agent"] == "emma"]


async def test_emma_writes_the_spec_first(make, project):
    emma = FakeEmma("规格 1", "规格 2", None)
    manager = make(APP, NEW, app("3"), run_emma=emma)
    first = await generated(manager, project)
    assert emma.calls == [("做一个应用", None, [])]
    assert manager.alex.tasks[0].spec == "规格 1" and manager.alex.tasks[0].files == {}
    assert (await get(Version, first)).files == APP | {"/SPEC.md": "规格 1"}
    [run] = await runs_of(project.id)
    assert await emma_steps(run.id) == [("start", None), ("spec", "规格 1")]
    assert run.cost_cny == 4

    for expected in ("规格 2", "规格 2"):
        run = await starter(manager, project)(RunKind.edit, "改一下")
        version_id = await verifying(run)
        assert (await get(Version, version_id)).files["/SPEC.md"] == expected
        await manager.report(version_id, OK)
        await until(run.id, RunStatus.succeeded)
    assert emma.calls[1][:2] == ("改一下", "规格 1") and emma.calls[1][2][0] == ("user", "做一个应用")
    assert await emma_steps(run.id) == [("start", None), ("unchanged", None)]


async def test_manager_emma_down(make, project):
    manager = make(APP, run_emma=FakeEmma(ModelUnavailable()))
    await generated(manager, project)
    [run] = await runs_of(project.id)
    assert await emma_steps(run.id) == [("start", None), ("failed", None)]
    assert manager.alex.tasks[0].spec is None


async def test_a_new_spec_alone_makes_no_version(make, project):
    manager = make(APP, run_emma=FakeEmma("规格 1", "规格 2"))
    first = await generated(manager, project)
    run = await starter(manager, project)(RunKind.edit, "怎么玩？")
    assert (await until(run.id, *FINISHED)).status == RunStatus.succeeded
    assert [v.id for v in await versions_of(project.id)] == [first]


async def test_repair_skips_emma(make, project):
    emma = FakeEmma("规格 1")
    manager = make(APP, app("1"), app("2"), app("2"), app("2"), app("2"), app("5"), run_emma=emma, break_app=breaker())
    first = await generated(manager, project)
    await manager.report(first, crash())
    run = (await runs_of(project.id))[1]
    second = await next_version(run, first)
    await manager.report(second, OK)
    await until(run.id, RunStatus.succeeded)

    run = await start_break(manager, project)
    broken = await verifying(run)
    await manager.report(broken, crash())
    third = await next_version(run, broken)
    await manager.report(third, crash())
    await until(run.id, RunStatus.failed)
    run = await manager.retry(project.id, session_id=project.session_id, ip_hash="ip")
    await verifying(run)
    assert len(emma.calls) == 1
    assert {v.files["/SPEC.md"] for v in await versions_of(project.id)} == {"规格 1"}


async def test_parallel_starts_cannot_pass_the_limit(make, owner, db, settings):
    settings.runs_per_session = 3
    manager = make()
    projects = [Project(session_id=owner.id, title=str(i)) for i in range(8)]
    db.add_all(projects)
    await db.commit()
    results = await asyncio.gather(*(starter(manager, p)() for p in projects), return_exceptions=True)
    assert sum(isinstance(r, Run) for r in results) == 3
    assert sum(isinstance(r, LimitReached) for r in results) == 5


async def test_a_run_stops_when_the_site_budget_is_spent(make, project, settings):
    settings.site_cost_cny = 3
    manager = make({}, {}, APP)  # Each attempt costs 2.
    run = await starter(manager, project)()
    done = await until(run.id, *FINISHED)
    assert (done.status, done.cost_cny) == (RunStatus.failed, 4)
    assert "全站的额度已用完" in done.end_reason and len(manager.alex.tasks) == 2
