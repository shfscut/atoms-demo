import asyncio

from sqlalchemy import select

from app.agents.alex import AlexResult
from app.agents.llm import Usage
from app.builder import BuildResult
from app.db import session_factory
from app.models import Project, Run, RunEvent, RunKind, RunStatus, Version

APP = {"/src/App.tsx": "export default () => null"}


class FakeAlex:
    """Each call takes the next scripted step: files to return, an exception to raise, or an async function."""

    def __init__(self, *script):
        self.script = list(script)
        self.tasks = []

    async def __call__(self, task, on_step, on_usage):
        self.tasks.append(task)
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if callable(step):
            step = await step()
        if isinstance(step, Exception):
            raise step
        on_usage("kimi-k3.2-flash", Usage(1_000_000, 0, 0))
        for path in step:
            await on_step("write", path)
        return AlexResult(files=step, reply=f"回复{len(self.tasks)}", usage=Usage())


async def fake_build(files, types=True):
    if "/src/App.tsx" not in files:
        return BuildResult(ok=False, error="缺少 /src/App.tsx")
    code = files["/src/App.tsx"]
    if code.startswith("BAD"):
        return BuildResult(ok=False, error=f"语法错误：{code}")
    return BuildResult(ok=True, js=f"js:{code}", css="css")


async def fake_break(files, strategy):
    return files | {"/src/App.tsx": strategy}


async def get(model, key):
    async with session_factory()() as db:
        return await db.get(model, key)


async def until(run_id, *statuses) -> Run:
    async with asyncio.timeout(3):
        while (run := await get(Run, run_id)).status not in statuses:
            await asyncio.sleep(0.005)
    return run


async def events_of(run_id) -> list[tuple[str, dict]]:
    async with session_factory()() as db:
        rows = await db.scalars(select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.seq))
        return [(e.type, e.data) for e in rows]


async def versions_of(project_id) -> list[Version]:
    async with session_factory()() as db:
        return list(await db.scalars(select(Version).where(Version.project_id == project_id).order_by(Version.number)))


async def current_of(project_id) -> str | None:
    return (await get(Project, project_id)).current_version_id


def starter(manager, project):
    async def start(kind=RunKind.generate, prompt="做一个应用", to=project):
        return await manager.start(to.id, kind, prompt=prompt, session_id=to.session_id, ip_hash="ip")

    return start


FINISHED = (
    RunStatus.succeeded,
    RunStatus.failed,
    RunStatus.unverified,
    RunStatus.stopped,
    RunStatus.interrupted,
)
