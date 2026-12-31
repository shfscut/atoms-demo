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
    async def _run(main, current=None, fallback=None, request=""):
        monkeypatch.setattr(llm, "make_llm", lambda which: main if which == "main" else fallback)
        usage = []
        files = {"/src/App.tsx": "<button>添加</button>", "/src/a.css": ".secret{}"}
        return await run_tina(SPEC, files, current, lambda model, u: usage.append((model, u)), request), usage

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


# A search was added to a ledger that already had six tests. She kept them all, had no room for a seventh, and the
# visitor read that everything had passed.
async def test_an_edit_leaves_room_for_the_new_feature(run):
    old = [check(f"旧{i}") for i in range(6)]
    model = fake(reply(answer(*[check(f"新{i}") for i in range(3)], *old)))
    result, _ = await run(model, current=answer(*old), request="加上搜索")
    assert "加上搜索" in sent(model) and "最多 8 个" in sent(model)
    assert len(result.checklist.checks) == 8


async def test_a_new_app_has_no_request_to_test(run):
    model = fake(reply(answer(check())))
    await run(model, request="做一个待办")
    assert "做一个待办" not in sent(model) and f"最多 {MAX_CHECKS} 个" in sent(model)


async def test_the_tests_stop_growing(run):
    model = fake(reply(answer(check("新"))))
    await run(model, current=answer(*[check(str(i)) for i in range(11)]), request="加上搜索")
    assert "最多 12 个" in sent(model)


async def test_asks_again_if_nothing_is_about_the_new_feature(run):
    old = answer(check("旧"), manual=["颜色"])
    model = fake(reply(old), reply(answer(check("能搜索"), check("旧"))))
    result, usage = await run(model, current=old, request="加上搜索")
    assert [c.name for c in result.checklist.checks] == ["能搜索", "旧"] and len(usage) == 2


async def test_naming_what_the_visitor_has_to_check_is_enough(run):
    model = fake(reply(answer(check("旧"), manual=["选“快”后蛇走得更快"])))
    result, usage = await run(model, current=answer(check("旧")), request="加上速度选择")
    assert result.checklist.manual == ["选“快”后蛇走得更快"] and len(usage) == 1


async def test_keeps_the_old_tests_if_she_insists(run):
    old = answer(check("旧"))
    result, usage = await run(fake(reply(old), reply(old)), current=old, request="标题改短一点")
    assert [c.name for c in result.checklist.checks] == ["旧"] and len(usage) == 2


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


def test_numbers_may_be_written_without_quotes():
    # She once wrote every waiting time like this, and lost all her tests.
    steps = [{"action": "wait", "value": 2000}, {"action": "click", "target": 7}, {"action": "see", "target": "得分 1"}]
    [kept] = parse(answer(check("暂停", steps))).checks
    assert [(s.value, s.target) for s in kept.steps] == [("2000", ""), ("", "7"), ("", "得分 1")]


async def test_asks_again_if_no_check_can_be_used(run):
    useless = check("未知动作", [{"action": "eval", "target": "x"}])
    result, usage = await run(fake(reply(answer(useless, manual=["颜色"])), reply(answer(check()))))
    assert [c.name for c in result.checklist.checks] == ["能添加"] and len(usage) == 2


def test_a_test_may_play_several_rounds():
    # Three wins on one board took her 34 steps.
    see = {"action": "see", "target": "X 获胜"}
    assert parse(answer(check("三种连线", [see] * 40))).checks
    assert parse(answer(check("没完没了", [see] * 41))) is None


def test_an_app_may_have_nothing_to_test():
    assert parse(answer(manual=["颜色是否好看"])).manual == ["颜色是否好看"]


def test_limits_the_number_of_checks():
    assert len(parse(answer(*[check(str(i)) for i in range(20)])).checks) == MAX_CHECKS


async def test_asks_again_after_an_unusable_answer(run):
    result, usage = await run(fake(reply('{"checks": [{"name": "少了括号"'), reply(answer(check()))))
    assert [c.name for c in result.checklist.checks] == ["能添加"]
    assert len(usage) == 2 and result.usage == Usage(20, 10, 0)
    result, usage = await run(fake(reply("抱歉"), reply("抱歉")))
    assert result.checklist is None and len(usage) == 2
