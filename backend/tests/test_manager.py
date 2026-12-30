import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.agents.llm import ModelUnavailable
from app.models import ErrorInfo, Message, Project, Run, RunKind, RunStatus, Version, VersionSource, VersionStatus, add_version
from app.runs.manager import ProjectBusy, Report, RunManager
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


async def test_generate_without_app_fails(make, project):
    run = await starter(make({}), project)()
    done = await until(run.id, *FINISHED)
    assert done.status == RunStatus.failed
    assert "缺少 /src/App.tsx" in done.end_reason
    assert await versions_of(project.id) == []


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
    manager = make(APP, NEW)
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
    manager = make(APP, NEW)
    run = await starter(manager, project)()
    broken = await verifying(run)
    await manager.report(broken, crash())
    await until(run.id, RunStatus.failed)

    run = await starter(manager, project)(RunKind.edit, "修一下")
    version = await get(Version, await verifying(run))
    assert manager.alex.tasks[1].files == APP
    assert version.base_version_id == broken


async def test_edit_after_a_failed_build_starts_from_its_files(make, project):
    bad = {"/src/App.tsx": "BAD"}
    manager = make(bad, NEW)
    run = await starter(manager, project)()
    await until(run.id, RunStatus.failed)
    run = await starter(manager, project)(RunKind.edit, "修一下")
    assert (await get(Version, await verifying(run))).base_version_id is None
    assert (manager.alex.tasks[1].mode, manager.alex.tasks[1].files) == ("edit", bad)


async def test_edit_with_nothing_to_edit_generates_from_the_conversation(make, project):
    manager = make(ModelUnavailable(), APP)
    run = await starter(manager, project)(prompt="做一个番茄钟")
    await until(run.id, RunStatus.failed)
    run = await starter(manager, project)(RunKind.edit, "再试一次")
    await verifying(run)
    task = manager.alex.tasks[1]
    assert (task.mode, task.files, task.history) == ("generate", {}, [("user", "做一个番茄钟")])
