import asyncio

import httpx
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import events
from app.db import engine
from app.main import create_app
from app.models import Project, Run, RunStatus, add_version
from app.runs.manager import RunManager
from tests.helpers import APP, FINISHED, FakeAlex, fake_break, fake_build, until


@pytest_asyncio.fixture
async def manager(db):
    manager = RunManager(run_alex=FakeAlex(APP), build=fake_build, break_app=fake_break)
    yield manager
    await manager.close()


@pytest_asyncio.fixture
async def clients(manager):
    transport = httpx.ASGITransport(create_app(manager))
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://test") as mine,
        httpx.AsyncClient(transport=transport, base_url="http://test") as other,
    ):
        for client in (mine, other):
            await client.get("/api/projects")
        yield mine, other


async def generate(client, prompt="做一个贪吃蛇"):
    response = await client.post("/api/projects", json={"prompt": prompt})
    assert response.status_code == 201, response.text
    body = response.json()
    run = await until(body["run_id"], RunStatus.verifying)
    return body["project_id"], body["run_id"], run.candidate_version_id


async def test_full_flow(clients):
    mine, _ = clients
    project_id, run_id, version_id = await generate(mine)
    assert (await mine.post(f"/api/versions/{version_id}/reports", json={"result": "ok"})).status_code == 204
    assert (await mine.post(f"/api/versions/{version_id}/tests", json={"results": []})).status_code == 204
    await until(run_id, RunStatus.succeeded)

    project = (await mine.get(f"/api/projects/{project_id}")).json()
    assert project["title"] == "做一个贪吃蛇"
    assert project["current_version_id"] == version_id
    assert [(v["number"], v["status"]) for v in project["versions"]] == [(1, "ok")]
    [run] = project["runs"]
    assert (run["kind"], run["status"], run["prompt"]) == ("generate", "succeeded", "做一个贪吃蛇")
    assert run["events"][-1]["type"] == "done"

    version = (await mine.get(f"/api/versions/{version_id}")).json()
    assert version["files"] == APP and version["css"] == "css" and version["js"].startswith("js:")

    home = (await mine.get("/api/projects")).json()
    assert [p["id"] for p in home["projects"]] == [project_id]
    assert (home["examples"], home["remaining"]) == ([], 9)


async def test_invalid_prompts(clients, db):
    mine, _ = clients
    for prompt in ("", "  \n ", "字" * 2001):
        response = await mine.post("/api/projects", json={"prompt": prompt})
        assert response.status_code == 422
        assert response.json()["error"] == {"code": "invalid", "message": "请输入 1 到 2000 字的需求"}
    assert await db.scalar(select(func.count()).select_from(Run)) == 0


async def test_limit(clients, settings):
    mine, _ = clients
    settings.runs_per_session = 1
    await generate(mine)
    response = await mine.post("/api/projects", json={"prompt": "再来一个"})
    assert (response.status_code, response.json()["error"]["code"]) == (429, "limit")
    assert len((await mine.get("/api/projects")).json()["projects"]) == 1


async def test_other_session_gets_404(clients):
    mine, other = clients
    project_id, run_id, version_id = await generate(mine)
    for method, url, body in (
        ("GET", f"/api/projects/{project_id}", None),
        ("GET", f"/api/versions/{version_id}", None),
        ("POST", f"/api/versions/{version_id}/reports", {"result": "ok"}),
        ("POST", f"/api/versions/{version_id}/tests", {"results": []}),
        ("POST", f"/api/runs/{run_id}/stop", None),
        ("GET", f"/api/runs/{run_id}/events", None),
        ("GET", "/api/versions/nope", None),
        ("GET", "/api/runs/nope/events", None),
    ):
        response = await other.request(method, url, json=body)
        assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found"), url
    assert (await until(run_id, RunStatus.verifying)).candidate_version_id == version_id


async def test_events_resume_and_close(clients):
    mine, _ = clients
    _, run_id, _ = await generate(mine)
    await mine.post(f"/api/runs/{run_id}/stop")
    everything = (await mine.get(f"/api/runs/{run_id}/events")).text
    assert everything.startswith('id: 1\nevent: status\ndata: {"status": "queued"')
    response = await mine.get(f"/api/runs/{run_id}/events", headers={"Last-Event-ID": "3"})
    assert response.headers["content-type"].startswith("text/event-stream")
    ids = [int(line[4:]) for line in response.text.splitlines() if line.startswith("id: ")]
    assert ids == list(range(4, everything.count("id: ") + 1))
    assert "event: done" in response.text
    assert (await mine.get(f"/api/runs/{run_id}/events?after=3")).text == response.text


async def test_stream_joins_history_and_live_events(clients, manager):
    mine, _ = clients
    _, run_id, version_id = await generate(mine)
    received = []

    async def listen():
        async for event in events.stream(run_id, 0):
            received.append(event.seq)

    listener = asyncio.create_task(listen())
    await asyncio.sleep(0)
    await mine.post(f"/api/versions/{version_id}/reports", json={"result": "ok"})
    await asyncio.wait_for(listener, 3)
    assert received == list(range(1, len(received) + 1))
    assert len(received) > 6


async def test_stream_heartbeat(clients, monkeypatch):
    mine, _ = clients
    _, run_id, _ = await generate(mine)
    monkeypatch.setattr(events, "HEARTBEAT", 0.01)
    async for event in events.stream(run_id, 1000):
        assert event is None
        break


async def test_healthz(clients):
    assert (await clients[0].get("/healthz")).json() == {"status": "ok"}


async def test_message_edits_the_project(clients, manager):
    mine, other = clients
    project_id, run_id, version_id = await generate(mine)
    url = f"/api/projects/{project_id}/messages"

    busy = await mine.post(url, json={"content": "加一个按钮"})
    assert (busy.status_code, busy.json()["error"]["code"]) == (409, "busy")

    await mine.post(f"/api/versions/{version_id}/reports", json={"result": "ok"})
    await until(run_id, RunStatus.succeeded)
    assert (await other.post(url, json={"content": "加一个按钮"})).status_code == 404
    empty = await mine.post(url, json={"content": "  "})
    assert (empty.status_code, empty.json()["error"]["message"]) == (422, "请输入 1 到 2000 字的需求")

    response = await mine.post(url, json={"content": "加一个按钮"})
    assert response.status_code == 201
    await until(response.json()["run_id"], RunStatus.succeeded)
    runs = (await mine.get(f"/api/projects/{project_id}")).json()["runs"]
    assert [(r["kind"], r["prompt"]) for r in runs] == [("generate", "做一个贪吃蛇"), ("edit", "加一个按钮")]


async def test_messages_count_towards_the_limit(clients, settings):
    mine, _ = clients
    settings.runs_per_session = 1
    project_id, run_id, _ = await generate(mine)
    await mine.post(f"/api/runs/{run_id}/stop")
    response = await mine.post(f"/api/projects/{project_id}/messages", json={"content": "加一个按钮"})
    assert (response.status_code, response.json()["error"]["code"]) == (429, "limit")


async def test_project_state_and_events_are_from_the_same_moment(clients, manager, monkeypatch):
    """Otherwise a page could load an old status with the event that changed it, and never catch up."""
    mine, _ = clients
    project_id, run_id, _ = await generate(mine)
    original = AsyncSession.scalars
    stopped = False

    async def scalars(self, statement, *args, **kwargs):
        nonlocal stopped
        result = await original(self, statement, *args, **kwargs)
        if not stopped and "FROM runs" in str(statement):
            stopped = True
            await manager.stop(run_id)
        return result

    monkeypatch.setattr(AsyncSession, "scalars", scalars)
    [run] = (await mine.get(f"/api/projects/{project_id}")).json()["runs"]
    assert stopped
    assert run["status"] == "verifying"
    assert "done" not in [e["type"] for e in run["events"]]


CRASH = {"result": "error", "error": {"kind": "runtime", "name": "TypeError", "message": "x", "stack": ""}}


async def finished_project(client):
    project_id, run_id, version_id = await generate(client)
    await client.post(f"/api/versions/{version_id}/reports", json={"result": "ok"})
    await until(run_id, RunStatus.succeeded)
    return project_id, version_id


async def test_retry(clients):
    mine, other = clients
    project_id, run_id, version_id = await generate(mine)
    url = f"/api/projects/{project_id}/retry"
    await mine.post(f"/api/versions/{version_id}/reports", json=CRASH)
    await until(run_id, RunStatus.failed)  # The fake Alex never changes anything.
    assert (await other.post(url)).status_code == 404
    before = (await mine.get("/api/projects")).json()["remaining"]
    response = await mine.post(url)
    assert response.status_code == 201
    await until(response.json()["run_id"], RunStatus.failed)
    assert (await mine.get("/api/projects")).json()["remaining"] == before - 1


async def test_retry_without_a_failure(clients):
    mine, _ = clients
    project_id, _ = await finished_project(mine)
    response = await mine.post(f"/api/projects/{project_id}/retry")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "nothing_to_retry")


async def test_auto_repair_limit_reached(clients, settings):
    mine, _ = clients
    project_id, version_id = await finished_project(mine)
    settings.auto_repairs_per_session = 0
    response = await mine.post(f"/api/versions/{version_id}/reports", json=CRASH)
    assert (response.status_code, response.json()["error"]["code"]) == (429, "limit")
    assert len((await mine.get(f"/api/projects/{project_id}")).json()["runs"]) == 1


async def test_visitors_cannot_start_repairs_on_examples(clients, db):
    mine, other = clients
    project_id, version_id = await finished_project(mine)
    project = await db.get(Project, project_id)
    project.is_example = True
    await db.commit()
    assert (await other.post(f"/api/versions/{version_id}/reports", json=CRASH)).status_code == 204
    assert len((await mine.get(f"/api/projects/{project_id}")).json()["runs"]) == 1


async def test_break(clients):
    mine, other = clients
    project_id, run_id, version_id = await generate(mine)
    url = f"/api/projects/{project_id}/break"
    await mine.post(f"/api/runs/{run_id}/stop")
    response = await mine.post(url)
    assert (response.status_code, response.json()["error"]["code"]) == (409, "cannot_break")

    project_id, _ = await finished_project(mine)
    url = f"/api/projects/{project_id}/break"
    assert (await other.post(url)).status_code == 404
    response = await mine.post(url)
    assert response.status_code == 201
    await until(response.json()["run_id"], RunStatus.verifying)


async def add_versions(db, project_id, *rows):
    """Adds versions given as (source, status, files) and returns their ids."""
    added = []
    for source, status, files in rows:
        version = await add_version(db, project_id, source, status=status, files=files, js=files["/src/App.tsx"], css="")
        added.append(version.id)
    await db.commit()
    return added


async def test_restore(clients, db):
    mine, other = clients
    project_id, first = await finished_project(mine)
    old = {"/src/App.tsx": "old", "/SPEC.md": "旧规格"}
    new = {"/src/App.tsx": "new", "/SPEC.md": "新规格"}
    second, _ = await add_versions(db, project_id, ("edit", "ok", old), ("edit", "ok", new))
    before = (await mine.get(f"/api/projects/{project_id}")).json()

    assert (await other.post(f"/api/versions/{second}/restore")).status_code == 404
    response = await mine.post(f"/api/versions/{second}/restore")
    assert response.status_code == 201
    restored = response.json()["version_id"]
    after = (await mine.get(f"/api/projects/{project_id}")).json()
    last = after["versions"][-1]
    assert (last["id"], last["number"], last["source"], last["status"]) == (restored, 4, "restore", "ok")
    assert last["base_version_id"] == second and after["current_version_id"] == restored
    assert len(after["versions"]) == 4 and len(after["runs"]) == len(before["runs"])
    assert after["remaining"] == before["remaining"]
    detail = (await mine.get(f"/api/versions/{restored}")).json()
    assert detail["files"] == old and detail["js"] == "old"


async def test_edit_continues_from_the_restored_version(clients, manager, db):
    mine, _ = clients
    project_id, _ = await finished_project(mine)
    old = {"/src/App.tsx": "old", "/SPEC.md": "旧规格"}
    [version_id] = await add_versions(db, project_id, ("edit", "ok", old))
    await mine.post(f"/api/versions/{version_id}/restore")
    run_id = (await mine.post(f"/api/projects/{project_id}/messages", json={"content": "改"})).json()["run_id"]
    await until(run_id, RunStatus.verifying, *FINISHED)
    task = manager._run_alex.tasks[-1]
    assert (task.files, task.spec) == ({"/src/App.tsx": "old"}, "旧规格")
    assert any("恢复" in content for _, content in task.history)


async def test_only_working_versions_can_be_restored(clients, db):
    mine, _ = clients
    project_id, _ = await finished_project(mine)
    files = {"/src/App.tsx": "x"}
    rows = [("edit", "error", files), ("edit", "unverified", files), ("edit", "pending", files), ("break", "ok", files)]
    for version_id in await add_versions(db, project_id, *rows):
        response = await mine.post(f"/api/versions/{version_id}/restore")
        assert (response.status_code, response.json()["error"]["code"]) == (409, "cannot_restore")


async def test_no_restore_during_a_run(clients):
    mine, _ = clients
    project_id, version_id = await finished_project(mine)
    run_id = (await mine.post(f"/api/projects/{project_id}/break")).json()["run_id"]
    await until(run_id, RunStatus.verifying)
    response = await mine.post(f"/api/versions/{version_id}/restore")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "busy")


async def test_forged_crashes_on_copies_are_limited_by_ip(clients, db, settings):
    settings.auto_repairs_per_ip = 1
    codes = []
    for client in clients:
        _, version_id = await finished_project(client)
        codes.append((await client.post(f"/api/versions/{version_id}/reports", json=CRASH)).status_code)
    assert codes == [204, 429]


async def test_restores_are_limited(clients, settings):
    mine, _ = clients
    settings.restores_per_project = 2
    _, version_id = await finished_project(mine)
    codes = [(await mine.post(f"/api/versions/{version_id}/restore")).status_code for _ in range(3)]
    assert codes == [201, 201, 429]


async def test_limited_visitor_leaves_no_empty_project(clients, settings):
    mine, _ = clients
    settings.runs_per_session = 0
    assert (await mine.post("/api/projects", json={"prompt": "做一个应用"})).status_code == 429
    assert (await mine.get("/api/projects")).json()["projects"] == []


async def test_event_streams_hold_no_database_connection(clients, manager):
    mine, _ = clients
    _, run_id, _ = await generate(mine)
    before = engine().pool.checkedout()
    app = create_app(manager)
    started, leave = asyncio.Event(), asyncio.Event()

    async def receive():
        await leave.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body" and message.get("body"):
            started.set()

    cookie = "; ".join(f"{k}={v}" for k, v in mine.cookies.items()).encode()
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.0"}, "http_version": "1.1", "method": "GET",
        "scheme": "http", "path": f"/api/runs/{run_id}/events", "raw_path": b"", "query_string": b"",
        "root_path": "", "headers": [(b"cookie", cookie)], "client": ("1.1.1.1", 1), "server": ("test", 80),
    }  # fmt: skip
    task = asyncio.create_task(app(scope, receive, send))
    await asyncio.wait_for(started.wait(), 5)
    await asyncio.sleep(0.1)
    held = engine().pool.checkedout() - before
    leave.set()
    await asyncio.wait_for(task, 5)
    assert held == 0
