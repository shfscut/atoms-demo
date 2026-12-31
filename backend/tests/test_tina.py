import json

import pytest

from app.agents import llm
from app.agents.llm import Usage
from app.agents.tina import MAX_CHECKS, parse, run_tina
from tests.test_alex import fake, status_error
from tests.test_emma import SPEC, reply, sent


def check(name="能添加", steps=None):
    return {"name": name, "steps": steps or [{"action": "click", "target": "添加"}, {"action": "see", "target": "买菜"}]}


def answer(*checks, manual=()):
    return json.dumps({"checks": list(checks), "manual": list(manual)}, ensure_ascii=False)


@pytest.fixture
def run(monkeypatch):
    async def _run(main, current=None, fallback=None):
        monkeypatch.setattr(llm, "make_llm", lambda which: main if which == "main" else fallback)
        usage = []
        files = {"/src/App.tsx": "<button>添加</button>", "/src/a.css": ".secret{}"}
        return await run_tina(SPEC, files, current, lambda model, u: usage.append((model, u))), usage

    return _run


async def test_writes_checks_from_the_spec(run):
    model = fake(reply(f"```json\n{answer(check(), manual=['颜色是否好看'])}\n```"))
    result, usage = await run(model)
    assert [c.name for c in result.checklist.checks] == ["能添加"]
    assert result.checklist.manual == ["颜色是否好看"]
    assert usage == [("fake", Usage(10, 5, 0))]
    prompt = sent(model)
    assert SPEC in prompt and "<button>添加</button>" in prompt
    assert ".secret" not in prompt and "已有下面的测试" not in prompt


async def test_updates_existing_checks(run):
    model = fake(reply(answer(check())))
    await run(model, current=answer(check("旧测试")))
    assert "旧测试" in sent(model) and "原样保留" in sent(model)


async def test_uses_the_fallback(run):
    result, _ = await run(fake(status_error(503)), fallback=fake(reply(answer(check()))))
    assert len(result.checklist.checks) == 1


@pytest.mark.parametrize("text", ["", "抱歉", "{不是 JSON}", "[]", '{"checks": 1}'])
def test_unusable_answer(text):
    assert parse(text) is None


def test_drops_only_the_bad_checks():
    bad = [
        check("未知动作", [{"action": "eval", "target": "x"}, {"action": "see", "target": "x"}]),
        check("什么也没验证", [{"action": "click", "target": "x"}]),
        {"name": "没有步骤", "steps": []},
        check("等太久", [{"action": "wait", "value": "3000"}] * 4 + [{"action": "see", "target": "x"}]),
        check("等多久", [{"action": "wait", "value": "一会儿"}, {"action": "see", "target": "x"}]),
        "x",
    ]
    assert [c.name for c in parse(answer(*bad, check())).checks] == ["能添加"]


def test_limits_the_number_of_checks():
    assert len(parse(answer(*[check(str(i)) for i in range(20)])).checks) == MAX_CHECKS
