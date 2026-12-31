import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGenerationChunk, LLMResult
from sqlalchemy import select

from app.agents import llm, trace
from app.agents.alex import AlexTask, run_alex
from app.agents.llm import ModelUnavailable
from app.agents.tina import run_tina
from app.agents.trace import Recorder, delete_old, tracing
from app.db import session_factory
from app.main import create_app
from app.models import ModelCall, Run, RunKind, RunStatus
from app.runs.manager import RunManager
from tests.helpers import fake_build
from tests.test_alex import APP, call, fake
from tests.test_emma import SPEC, reply
from tests.test_tina import answer, check


@pytest_asyncio.fixture
async def start(db, project):
    async def _start():
        run = Run(
            project_id=project.id,
            session_id=project.session_id,
            kind=RunKind.example,
            status=RunStatus.succeeded,
            ip_hash="ip",
        )
        db.add(run)
        await db.commit()
        return run.id

    return _start


@pytest.fixture
def use(monkeypatch):
    def _use(*responses):
        model = fake(*responses)
        model.callbacks = [Recorder()]
        monkeypatch.setattr(llm, "make_llm", lambda which: model if which == "main" else None)

    return _use


async def tina():
    return await run_tina(SPEC, {"/src/App.tsx": APP}, None, lambda *_: None)


async def alex(prompt="做一个应用"):
    async def on_step(action, path):
        pass

    return await run_alex(AlexTask("generate", prompt, {}), on_step, lambda *_: None)


async def calls(run_id=None) -> list[ModelCall]:
    async with session_factory()() as db:
        query = select(ModelCall).order_by(ModelCall.created_at)
        return list(await db.scalars(query.where(ModelCall.run_id == run_id) if run_id else query))


async def test_stores_the_whole_input_and_output(start, use):
    use(reply("抱歉，我写不出来"), reply(answer(check())))
    run_id = await start()
    with tracing(run_id, "tina"):
        await tina()
    first, second = await calls(run_id)
    assert (first.agent, first.model, first.status, first.error) == ("tina", "fake", "ok", None)
    assert first.output["content"] == "抱歉，我写不出来"  # What a warning in the log would cut short.
    assert [m["role"] for m in first.input] == ["system", "human"]
    assert SPEC in first.input[1]["content"] and APP in first.input[1]["content"]
    assert (first.tokens_in, first.tokens_out) == (10, 5)
    assert first.ended_at >= first.created_at
    assert second.output["content"] == answer(check())


async def test_stores_thoughts_and_tool_use(start, use):
    use(call("write_file", "先想一想", file_path="/src/App.tsx", content=APP), AIMessage("完成"))
    run_id = await start()
    with tracing(run_id, "alex"):
        await alex()
    first, second = await calls(run_id)
    assert first.output["reasoning"] == "先想一想"
    assert first.output["tool_calls"][0]["name"] == "write_file"
    assert first.output["tool_calls"][0]["args"]["content"] == APP
    assert [m["role"] for m in second.input] == ["system", "human", "ai", "tool"]
    assert second.input[2] == first.output


async def test_tells_prompts_and_code_apart(start, use):
    use(reply(answer(check())))
    run_id = await start()
    with tracing(run_id, "tina"):
        await tina()
    use(AIMessage("完成"))
    with tracing(run_id, "alex"):
        await alex()
        await alex("另一个应用")
    a, b, c = await calls(run_id)
    assert a.prompt_hash != b.prompt_hash == c.prompt_hash  # Depends on the instructions, not on the request.
    assert a.code_hash == b.code_hash == trace.code_hash()


async def test_stores_a_failed_call(start, use):
    use(TimeoutError("stream stalled"))
    run_id = await start()
    with tracing(run_id, "tina"), pytest.raises(ModelUnavailable):
        await tina()
    [failed] = await calls(run_id)
    assert (failed.status, failed.error, failed.output) == ("error", "TimeoutError: stream stalled", None)
    assert failed.input and failed.ended_at


async def test_keeps_what_arrived_before_an_error(start):
    call_id, half = uuid4(), ChatGenerationChunk(message=AIMessageChunk("写了一半"))
    with tracing(await start(), "tina"):
        await Recorder().on_chat_model_start({}, [[HumanMessage("写测试")]], run_id=call_id)
        nothing = ChatGenerationChunk(message=AIMessageChunk(""))
        await Recorder().on_llm_error(
            TimeoutError(), run_id=call_id, response=LLMResult(generations=[[half], [nothing]])
        )
    [failed] = await calls()
    assert (failed.status, failed.error, failed.output["content"]) == ("error", "TimeoutError", "写了一半")


async def test_a_call_is_visible_before_it_ends(start):
    run_id = await start()
    with tracing(run_id, "tina"):
        await Recorder().on_chat_model_start({}, [[HumanMessage("一")]], run_id=uuid4())
    [open_call] = await calls(run_id)
    assert (open_call.status, open_call.ended_at) == ("running", None)


async def test_runs_at_the_same_time_are_kept_apart(start, use):
    use(AIMessage("完成"))

    async def one(run_id, prompt):
        with tracing(run_id, "alex"):
            await alex(prompt)

    ids = [await start(), await start()]
    await asyncio.gather(*(one(run_id, f"应用 {run_id}") for run_id in ids))
    for run_id in ids:
        [only] = await calls(run_id)
        assert f"应用 {run_id}" in only.input[-1]["content"]


async def test_ignores_calls_of_nobody(db, use):
    use(reply(answer(check())))
    await tina()
    assert await calls() == []


async def test_the_agent_goes_on_if_storing_fails(start, use, monkeypatch):
    def broken():
        raise ConnectionError("no database")

    use(reply(answer(check())))
    monkeypatch.setattr(trace, "session_factory", broken)
    with tracing(await start(), "tina"):
        assert (await tina()).checklist


async def test_deletes_old_calls(start, use, settings):
    settings.keep_model_calls_days = 14
    use(reply(answer(check())))
    run_id = await start()
    with tracing(run_id, "tina"):
        await tina()
        await tina()
    old, new = await calls(run_id)
    async with session_factory()() as db:
        (await db.get(ModelCall, old.id)).created_at = datetime.now(UTC) - timedelta(days=15)
        await db.commit()
    await delete_old()
    assert [c.id for c in await calls(run_id)] == [new.id]


async def test_the_server_deletes_old_calls(db, monkeypatch):
    deleted = asyncio.Event()

    async def delete():
        deleted.set()

    monkeypatch.setattr(trace, "delete_old", delete)
    app = create_app(RunManager(run_alex=None, build=fake_build))
    async with app.router.lifespan_context(app):
        await asyncio.wait_for(deleted.wait(), 2)
