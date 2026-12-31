"""The functional tests that run after a version has loaded without a crash."""

import asyncio

import pytest
import pytest_asyncio

from app.agents import trace
from app.agents.llm import ModelUnavailable, Usage
from app.agents.tina import Check, Checklist, TinaResult
from app.models import Run, RunKind, RunStatus, VersionStatus
from app.runs.manager import TESTS, TINA_TIMEOUT, UNCHANGED, Report, RunManager, CheckReport, CheckResult
from tests.helpers import APP, FINISHED, FakeAlex, current_of, events_of, fake_build, get, starter, until, versions_of
from tests.test_manager import NEW, OK, FakeEmma, app, breaker, crash, next_version, runs_of, start_break, verifying

SEE = {"action": "see", "target": "买菜"}


def checklist(*names, manual=()):
    return Checklist(checks=[Check(name=n, steps=[SEE]) for n in names], manual=list(manual))


class FakeTina:
    """Each call takes the next scripted checklist, None for an unusable answer, an exception, or an async function."""

    def __init__(self, *script):
        self.script, self.calls, self.requests = list(script), [], []

    async def __call__(self, spec, files, current, on_usage, request):
        self.calls.append((spec, files, current))
        self.requests.append(request)
        step = self.script.pop(0)
        if callable(step):
            step = await step()
        if isinstance(step, Exception):
            raise step
        on_usage("kimi-k3.2-flash", Usage(1_000_000, 0, 0))
        return TinaResult(step, Usage())


@pytest_asyncio.fixture
async def make(db):
    managers = []

    def _make(*script, tina, specs=("规格 1",), **options):
        alex = FakeAlex(*script)
        manager = RunManager(run_alex=alex, build=fake_build, run_emma=FakeEmma(*specs), run_tina=tina, **options)
        manager.alex = alex
        managers.append(manager)
        return manager

    yield _make
    for manager in managers:
        await manager.close()


async def hang():
    await asyncio.sleep(30)


async def check_events(run_id):
    return [d for t, d in await events_of(run_id) if t == "tests"]


async def asked_to_test(run, version_id):
    """Waits until the browser is asked to test this version."""
    async with asyncio.timeout(3):
        while not any(d["state"] == "start" and d["version_id"] == version_id for d in await check_events(run.id)):
            await asyncio.sleep(0.005)


def results(*oks):
    return CheckReport(results=[CheckResult(ok=ok, detail="" if ok else "没有看到“买菜”") for ok in oks])


async def accept(manager, run, version_id, *oks):
    await manager.report(version_id, OK)
    await asked_to_test(run, version_id)
    manager.report_tests(version_id, results(*oks))


async def replies(run_id):
    return [d["content"] for t, d in await events_of(run_id) if t == "message"]


async def test_passing_tests(make, project):
    tina = FakeTina(checklist("能添加", "能删除", manual=["颜色"]))
    manager = make(APP, tina=tina)
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await accept(manager, run, version_id, True, True)
    done = await until(run.id, *FINISHED)
    assert (done.status, done.repair_count, done.cost_cny) == (RunStatus.succeeded, 0, 6)
    assert tina.calls == [("规格 1", APP, None)]
    version = await get(type((await versions_of(project.id))[0]), version_id)
    assert Checklist.model_validate_json(version.files[TESTS]) == checklist("能添加", "能删除", manual=["颜色"])
    start, end = await check_events(run.id)
    assert start == {"state": "start", "version_id": version_id, "count": 2}
    assert [(r["name"], r["ok"]) for r in end["results"]] == [("能添加", True), ("能删除", True)]
    assert end["manual"] == ["颜色"]
    assert await replies(run.id) == ["回复1"]
    assert TESTS not in manager.alex.tasks[0].files


async def test_model_calls_are_stored_under_the_run_and_the_agent(make, project):
    manager, callers = make(APP, tina=FakeTina(checklist("能添加"))), []

    def spy(agent):
        async def call(*args):
            callers.append(trace._caller.get())
            return await agent(*args)

        return call

    manager._run_emma, manager._run_alex, manager._run_tina = map(
        spy, (manager._run_emma, manager._run_alex, manager._run_tina)
    )
    run = await starter(manager, project)()
    await accept(manager, run, await verifying(run), True)
    await until(run.id, *FINISHED)
    assert callers == [(run.id, "emma"), (run.id, "alex"), (run.id, "tina")]


async def test_the_app_is_usable_while_it_is_tested(make, project):
    manager = make(APP, tina=FakeTina(checklist("能添加")))
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await manager.report(version_id, OK)
    await asked_to_test(run, version_id)
    assert await current_of(project.id) == version_id
    assert (await get(Run, run.id)).status == RunStatus.verifying


async def test_the_app_is_usable_while_the_tests_are_written(make, project):
    manager = make(APP, tina=FakeTina(hang))
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await manager.report(version_id, OK)
    async with asyncio.timeout(3):
        while not manager._run_tina.calls:
            await asyncio.sleep(0.005)
    assert await current_of(project.id) == version_id
    assert await check_events(run.id) == []


async def test_a_failure_is_repaired_with_the_same_tests(make, project):
    tina = FakeTina(checklist("能添加", "能删除"))
    manager = make(APP, NEW, tina=tina)
    run = await starter(manager, project)()
    first = await verifying(run)
    await accept(manager, run, first, True, False)
    second = await next_version(run, first)
    task = manager.alex.tasks[1]
    assert (task.mode, task.failed_tests, task.files) == ("repair", True, APP)
    assert "能删除：没有看到“买菜”" in task.error and "能添加" not in task.error
    await accept(manager, run, second, True, True)
    done = await until(run.id, *FINISHED)
    assert (done.status, done.repair_count) == (RunStatus.succeeded, 1)
    assert len(tina.calls) == 1
    assert await current_of(project.id) == second
    assert await replies(run.id) == ["回复2"]


async def test_delivers_after_two_repairs_and_names_what_failed(make, project):
    manager = make(APP, app("1"), app("2"), tina=FakeTina(checklist("能添加", "能删除")))
    run = await starter(manager, project)()
    version_id = None
    for _ in range(3):
        version_id = await next_version(run, version_id)
        await accept(manager, run, version_id, True, False)
    done = await until(run.id, *FINISHED)
    assert (done.status, done.repair_count) == (RunStatus.succeeded, 2)
    assert await current_of(project.id) == version_id
    [reply] = await replies(run.id)
    assert reply.startswith("回复3") and "- 能删除" in reply and "能添加" not in reply


async def test_alex_may_find_the_test_wrong(make, project):
    manager = make(APP, tina=FakeTina(checklist("能添加")))  # Alex returns the same files again.
    run = await starter(manager, project)()
    first = await verifying(run)
    await accept(manager, run, first, False)
    done = await until(run.id, *FINISHED)
    assert (done.status, len(manager.alex.tasks)) == (RunStatus.succeeded, 2)
    assert await current_of(project.id) == first
    [reply] = await replies(run.id)
    assert "- 能添加" in reply and reply.endswith(UNCHANGED)
    assert "回复2" not in reply  # He once defended a right app with a wrong number.


@pytest.mark.parametrize("step", [app("BAD"), ModelUnavailable()])
async def test_a_repair_that_goes_wrong_keeps_the_working_version(make, project, step):
    manager = make(APP, step, tina=FakeTina(checklist("能添加")))
    run = await starter(manager, project)()
    first = await verifying(run)
    await accept(manager, run, first, False)
    done = await until(run.id, *FINISHED)
    assert (done.status, done.end_reason) == (RunStatus.succeeded, None)
    assert await current_of(project.id) == first
    assert (await replies(run.id))[0].startswith("回复1")


async def test_a_repair_that_crashes_is_repaired_too(make, project):
    manager = make(APP, app("1"), app("2"), tina=FakeTina(checklist("能添加")))
    run = await starter(manager, project)()
    first = await verifying(run)
    await accept(manager, run, first, False)
    second = await next_version(run, first)
    await manager.report(second, crash())
    third = await next_version(run, second)
    assert await current_of(project.id) == first
    await accept(manager, run, third, True)
    await until(run.id, RunStatus.succeeded)
    assert await current_of(project.id) == third


async def test_closing_the_page_does_not_fail_the_run(make, project):
    manager = make(APP, tina=FakeTina(checklist("能添加")), tests_timeout=0.05)
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await manager.report(version_id, OK)
    done = await until(run.id, *FINISHED)
    assert done.status == RunStatus.succeeded
    assert (await check_events(run.id))[-1]["results"] == []
    manager.report_tests(version_id, results(False))  # Too late, ignored.
    assert len(await runs_of(project.id)) == 1


async def test_coming_back_late_continues_the_same_run(db):
    """Visitors look at something else while the app is made. The run has to be there when they return."""
    manager = RunManager(run_alex=None, build=None)
    assert manager._verify_timeout == manager._tests_timeout == 30 * 60


async def test_a_page_that_cannot_test_ends_the_waiting(make, project):
    manager = make(APP, tina=FakeTina(checklist("能添加")))
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await accept(manager, run, version_id)  # No results at all.
    assert (await until(run.id, *FINISHED)).status == RunStatus.succeeded
    assert (await check_events(run.id))[-1]["results"] == []


async def test_a_report_of_the_wrong_length_is_not_believed(make, project):
    manager = make(APP, tina=FakeTina(checklist("能添加")))
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await accept(manager, run, version_id, False, False)
    assert (await until(run.id, *FINISHED)).status == RunStatus.succeeded
    assert (await check_events(run.id))[-1]["results"] == []


@pytest.mark.parametrize("answer", [None, ModelUnavailable(), hang])
async def test_without_tests_the_app_is_still_delivered(make, project, answer, monkeypatch):
    monkeypatch.setattr("app.runs.manager.TINA_TIMEOUT", 0.05)
    manager = make(APP, tina=FakeTina(answer))
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await manager.report(version_id, OK)
    assert (await until(run.id, *FINISHED)).status == RunStatus.succeeded
    assert await check_events(run.id) == []
    steps = [d["action"] for t, d in await events_of(run.id) if t == "step" and d["agent"] == "tina"]
    assert steps == ["start", "failed"]


async def test_tests_that_take_too_long_are_still_paid_for(make, project, monkeypatch):
    monkeypatch.setattr("app.runs.manager.TINA_TIMEOUT", 0.05)

    async def tina(spec, files, current, on_usage, request):
        try:
            await hang()
        finally:
            on_usage("kimi-k3.1-pro", Usage(1_000_000, 0, 0))

    manager = make(APP, tina=tina)
    run = await starter(manager, project)()
    before = manager._spending[run.id].cost
    await manager.report(await verifying(run), OK)
    done = await until(run.id, *FINISHED)
    assert done.status == RunStatus.succeeded
    assert done.cost_cny - before >= 13


def test_tina_has_time_for_a_large_app():
    """For a kanban board of 600 lines she needed between 64 and more than 120 seconds."""
    assert TINA_TIMEOUT == 240


async def test_an_edit_updates_the_tests_only_with_the_spec(make, project):
    tina = FakeTina(checklist("一"), checklist("一", "二"))
    manager = make(APP, app("1"), app("2"), tina=tina, specs=("规格 1", None, "规格 2"))
    run = await starter(manager, project)()
    await accept(manager, run, await verifying(run), True)
    await until(run.id, RunStatus.succeeded)

    run = await starter(manager, project)(RunKind.edit, "换个颜色")
    await accept(manager, run, await verifying(run), True)  # The old tests guard the old features.
    await until(run.id, RunStatus.succeeded)
    assert len(tina.calls) == 1

    run = await starter(manager, project)(RunKind.edit, "加功能")
    await accept(manager, run, await verifying(run), True, True)
    await until(run.id, RunStatus.succeeded)
    spec, _, current = tina.calls[1]
    assert tina.requests[1] == "加功能"
    assert spec == "规格 2" and Checklist.model_validate_json(current) == checklist("一")


async def test_retrying_a_failed_edit_still_updates_the_tests(make, project):
    tina = FakeTina(checklist("旧"), checklist("新", "旧"))
    manager = make(APP, *map(app, "1234"), app("好"), tina=tina, specs=("规格 1", "规格 2"))
    run = await starter(manager, project)()
    await accept(manager, run, await verifying(run), True)
    await until(run.id, RunStatus.succeeded)

    run = await starter(manager, project)(RunKind.edit, "加功能")
    broken = None
    for _ in range(4):
        broken = await next_version(run, broken)
        await manager.report(broken, crash())
    await until(run.id, RunStatus.failed)

    retry = await manager.retry(project.id, session_id=project.session_id, ip_hash="ip")
    await accept(manager, retry, await verifying(retry), True, True)
    await until(retry.id, RunStatus.succeeded)
    assert tina.requests == ["做一个应用", "加功能"]


async def test_broken_app_is_tested_after_its_repair(make, project):
    tina = FakeTina(checklist("能添加"))
    manager = make(APP, NEW, tina=tina, break_app=breaker())
    run = await starter(manager, project)()
    await accept(manager, run, await verifying(run), True)
    await until(run.id, RunStatus.succeeded)

    run = await start_break(manager, project)
    broken = await verifying(run)
    await manager.report(broken, crash())
    fixed = await next_version(run, broken)
    await accept(manager, run, fixed, True)
    await until(run.id, RunStatus.succeeded)
    assert [d["version_id"] for d in await check_events(run.id)] == [fixed, fixed]
    assert len(tina.calls) == 1


async def test_stop_while_testing(make, project):
    manager = make(APP, tina=FakeTina(checklist("能添加")))
    run = await starter(manager, project)()
    version_id = await verifying(run)
    await manager.report(version_id, OK)
    await asked_to_test(run, version_id)
    await manager.stop(run.id)
    assert (await get(Run, run.id)).status == RunStatus.stopped
    [version] = await versions_of(project.id)
    assert version.status == VersionStatus.ok


async def test_retry_after_a_restart_during_a_test_repair(make, project):
    before = make(APP, hang, tina=FakeTina(checklist("能添加")))
    run = await starter(before, project)()
    first = await verifying(run)
    await accept(before, run, first, False)
    async with asyncio.timeout(3):
        while len(before.alex.tasks) < 2:
            await asyncio.sleep(0.005)
    await before.close()
    manager = make(APP, tina=FakeTina())  # Alex finds nothing to change.
    await manager.recover()
    retry = await manager.retry(project.id, session_id=project.session_id, ip_hash="ip")
    assert (await until(retry.id, *FINISHED)).status == RunStatus.succeeded
    assert await replies(retry.id) == [UNCHANGED]
    assert await current_of(project.id) == first
