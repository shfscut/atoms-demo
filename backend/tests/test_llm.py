import asyncio
import json

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.agents import llm
from app.agents.trace import Recorder
from app.config import Settings


@pytest.fixture
def settings(monkeypatch):
    value = Settings(
        _env_file=None, llm_base_url="http://llm.test/v1", llm_api_key="k", llm_model="m", llm_reasoning_effort="low"
    )
    monkeypatch.setattr(llm, "get_settings", lambda: value)
    return value


def test_reasoning_is_sent_back(settings):
    messages = [
        HumanMessage("一"),
        AIMessage("二", additional_kwargs={"reasoning_content": "想"}),
        AIMessage("三"),
    ]
    sent = llm.make_llm("main")._get_request_payload(messages)["messages"]
    assert sent[1]["reasoning_content"] == "想"
    assert "reasoning_content" not in sent[0] and "reasoning_content" not in sent[2]


def test_request_parameters(settings):
    payload = llm.make_llm("main")._get_request_payload([HumanMessage("一")])
    assert "temperature" not in payload and "top_p" not in payload
    assert payload["model"] == "m"
    assert payload["extra_body"] == {"reasoning_effort": "low"}


def test_fallback_is_optional(settings):
    assert llm.make_llm("fallback") is None
    settings.fallback_llm_base_url = "http://b.test"
    settings.fallback_llm_api_key = "k2"
    settings.fallback_llm_model = "b"
    assert llm.make_llm("fallback").model_name == "b"


def test_every_model_is_recorded(settings):
    settings.fallback_llm_base_url, settings.fallback_llm_api_key, settings.fallback_llm_model = "http://b.test", "k", "b"
    for which in ("main", "fallback"):
        assert any(isinstance(c, Recorder) for c in llm.make_llm(which).callbacks)


def sse(*deltas, usage=None):
    base = {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m"}
    for delta in deltas:
        yield base | {"choices": [{"index": 0, "delta": {"role": "assistant"} | delta, "finish_reason": None}]}
    if usage:
        yield base | {"choices": [], "usage": usage}


@pytest.fixture
def ask(settings, monkeypatch):
    """Sends a prompt of 300 letters and 100 Chinese characters to a server that streams these chunks."""

    async def _ask(chunks=(), then=None, status=200, silence=None):
        async def body():
            for chunk in chunks:
                yield f"data: {json.dumps(chunk)}\n\n".encode()
            if then:
                await then()
            yield b"data: [DONE]\n\n"

        def handle(request):
            headers = {"content-type": "text/event-stream"}
            return httpx.Response(status, headers=headers, content=body()) if status == 200 else httpx.Response(status)

        client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        model = llm.ReasoningChat(
            model="m", api_key="k", api_base="http://llm.test/v1", streaming=True, stream_usage=True, max_retries=0,
            http_async_client=client, stream_chunk_timeout=silence,
        )
        monkeypatch.setattr(llm, "make_llm", lambda which: model if which == "main" else None)
        usage = []

        async def attempt(chat):
            answer = await chat.ainvoke("a" * 300 + "字" * 100)
            usage.append(("answer", llm.Usage.of(answer)))

        try:
            async with asyncio.timeout(0.5):
                await llm.with_fallback(attempt, lambda name, u: usage.append((name, u)))
        except Exception as error:
            return usage, error
        return usage, None

    return _ask


async def hang():
    await asyncio.sleep(30)


async def test_a_call_that_is_cut_off_is_still_paid_for(ask):
    usage, error = await ask(sse({"reasoning_content": "想" * 20}, {"content": "b" * 30}), then=hang)
    assert isinstance(error, TimeoutError)
    [(name, u)] = usage
    assert name == "m"
    assert 200 <= u.input <= 300  # The text is 200, and the request has a few more characters around it.
    assert u.output == 30


async def test_a_call_that_is_cut_off_before_the_answer_pays_for_the_question(ask):
    [(_, u)], _ = await ask(then=hang)
    assert u.input >= 200 and u.output == 0


async def test_a_dropped_connection_is_paid_for(ask):
    async def drop():
        raise httpx.ReadError("gone")

    usage, error = await ask(sse({"content": "b" * 30}), then=drop)
    assert error is not None
    assert [u.output for _, u in usage] == [10]


async def test_a_complete_answer_is_counted_once(ask):
    real = {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
    usage, error = await ask(sse({"content": "好"}, usage=real))
    assert (usage, error) == ([("answer", llm.Usage(7, 3))], None)


async def test_a_model_that_stays_silent_is_paid_for(ask):
    usage, error = await ask(then=hang, silence=0.1)
    assert isinstance(error, llm.ModelUnavailable)  # Not the time limit of the whole call.
    assert [u.input >= 200 for _, u in usage] == [True]


async def test_a_refused_call_is_free(ask):
    usage, error = await ask(status=503)
    assert isinstance(error, llm.ModelUnavailable) and usage == []
