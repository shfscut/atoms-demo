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
