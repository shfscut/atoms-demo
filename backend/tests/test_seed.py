import json

import httpx
import pytest_asyncio
from sqlalchemy import func, select

from app import seed
from app.main import create_app
from app.models import Message, Project, Run, RunStatus, Version
from app.runs.manager import RunManager
from tests.helpers import APP, FakeAlex, fake_break, fake_build, get, until, versions_of

FILES = APP | {"/SPEC.md": "# 贪吃蛇"}
EXAMPLE = {
    "key": "snake",
    "title": "贪吃蛇",
    "prompt": "做一个贪吃蛇",
    "reply": "做好了",
    "files": FILES,
    "events": [
        {"type": "status", "data": {"status": "queued", "repair_count": 0}},
        {"type": "version", "data": {"id": "", "number": 1, "source": "generate", "status": "ok"}},
        {"type": "tests", "data": {"state": "done", "version_id": "", "count": 0, "results": [], "manual": ["颜色"]}},
        {"type": "message", "data": {"role": "alex", "content": "做好了"}},
        {"type": "done", "data": {"status": "succeeded", "reason": None}},
    ],
}


@pytest_asyncio.fixture
async def seeded(db, tmp_path, monkeypatch):
    monkeypatch.setattr(seed, "EXAMPLES", tmp_path)
    monkeypatch.setattr(seed, "build", fake_build)
    (tmp_path / "snake.json").write_text(json.dumps(EXAMPLE))
    (tmp_path / "bad.json").write_text(json.dumps(EXAMPLE | {"key": "bad", "files": {}}))
    await seed.seed_examples(db)
    await seed.seed_examples(db)


@pytest_asyncio.fixture
async def visitor(seeded):
    manager = RunManager(run_alex=FakeAlex({"/src/App.tsx": "new"}), build=fake_build, break_app=fake_break)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(create_app(manager)), base_url="http://test") as client:
        await client.get("/api/projects")
        yield client
    await manager.close()


async def test_seeding_twice_adds_nothing(seeded, db):
    assert await db.scalar(select(func.count()).select_from(Project)) == 1
    assert await db.scalar(select(func.count()).select_from(Version)) == 1


async def test_example_is_visible_to_everyone(visitor):
    home = (await visitor.get("/api/projects")).json()
    assert [(p["id"], p["title"]) for p in home["examples"]] == [("example-snake", "贪吃蛇")]
    assert home["projects"] == []
    project = (await visitor.get("/api/projects/example-snake")).json()
    [version] = project["versions"]
    [run] = project["runs"]
    assert project["is_example"] and project["current_version_id"] == version["id"]
    assert (version["status"], run["status"], run["prompt"]) == ("ok", "succeeded", "做一个贪吃蛇")
    assert run["events"][1]["data"]["id"] == run["events"][2]["data"]["version_id"] == version["id"]


async def test_example_cannot_be_changed(visitor):
    for action, body in (("messages", {"content": "改"}), ("break", None), ("retry", None)):
        response = await visitor.post(f"/api/projects/example-snake/{action}", json=body)
        assert (response.status_code, response.json()["error"]["code"]) == (409, "example"), action


async def test_copy(visitor, db):
    response = await visitor.post("/api/projects/example-snake/copy")
    assert response.status_code == 201
    copy_id = response.json()["project_id"]
    home = (await visitor.get("/api/projects")).json()
    assert [p["id"] for p in home["projects"]] == [copy_id]
    assert (len(home["examples"]), home["remaining"]) == (1, 10)

    project = (await visitor.get(f"/api/projects/{copy_id}")).json()
    [version] = project["versions"]
    assert not project["is_example"] and project["current_version_id"] == version["id"] != "example-snake-v1"
    assert project["runs"][0]["events"][1]["data"]["id"] == version["id"]
    assert (await visitor.get(f"/api/versions/{version['id']}")).json()["files"] == FILES
    messages = await db.execute(select(Message.role, Message.content).where(Message.project_id == copy_id))
    assert [tuple(m) for m in messages] == [("user", "做一个贪吃蛇"), ("alex", "做好了")]

    response = await visitor.post(f"/api/projects/{copy_id}/break")
    assert response.status_code == 201
    await until(response.json()["run_id"], RunStatus.verifying)
    assert await db.scalar(select(func.count()).select_from(Run).where(Run.project_id == "example-snake")) == 1


async def test_only_examples_can_be_copied(visitor):
    copy_id = (await visitor.post("/api/projects/example-snake/copy")).json()["project_id"]
    for project_id in (copy_id, "nope"):
        assert (await visitor.post(f"/api/projects/{project_id}/copy")).status_code == 404


async def test_copies_are_limited_by_ip(visitor, settings):
    settings.copies_per_ip = 2
    codes = []
    for _ in range(3):
        visitor.cookies.clear()  # A new session each time must not help.
        codes.append((await visitor.post("/api/projects/example-snake/copy")).status_code)
    assert codes == [201, 201, 429]


async def test_a_changed_example_is_updated_in_place(seeded, db, tmp_path, visitor):
    copy_id = (await visitor.post("/api/projects/example-snake/copy")).json()["project_id"]
    fixed = FILES | {"/src/App.tsx": "export default () => 'fixed'"}

    (tmp_path / "snake.json").write_text(json.dumps(EXAMPLE | {"files": fixed | {"/src/App.tsx": "BAD"}}))
    await seed.seed_examples(db)
    assert (await get(Version, "example-snake-v1")).files == FILES  # One that does not build changes nothing.

    (tmp_path / "snake.json").write_text(json.dumps(EXAMPLE | {"files": fixed}))
    await seed.seed_examples(db)
    version = await get(Version, "example-snake-v1")
    assert (version.files, version.js, version.status) == (fixed, "js:" + fixed["/src/App.tsx"], "ok")
    assert await db.scalar(select(func.count()).select_from(Version).where(Version.project_id == "example-snake")) == 1
    [copied] = await versions_of(copy_id)
    assert copied.files == FILES  # What visitors made their own stays as it is.


async def test_a_new_record_of_an_example_replaces_the_old_one(seeded, tmp_path, db, visitor):
    events = [*EXAMPLE["events"][:3], {"type": "message", "data": {"role": "alex", "content": "新"}}]
    (tmp_path / "snake.json").write_text(json.dumps(EXAMPLE | {"events": events, "reply": "新", "prompt": "新需求"}))
    await seed.seed_examples(db)
    [run] = (await visitor.get("/api/projects/example-snake")).json()["runs"]
    assert (run["prompt"], [e["type"] for e in run["events"]]) == ("新需求", ["status", "version", "tests", "message"])
    assert run["events"][1]["data"]["id"] == "example-snake-v1"
    copy_id = (await visitor.post("/api/projects/example-snake/copy")).json()["project_id"]
    messages = await db.scalars(select(Message.content).where(Message.project_id == copy_id).order_by(Message.id))
    assert list(messages) == ["新需求", "新"]
