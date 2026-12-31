from datetime import UTC, datetime, timedelta

from app.models import ModelCall
from app.show_calls import render

START = datetime(2026, 12, 31, tzinfo=UTC)
ASKED = [{"role": "system", "content": "你是 Alex"}, {"role": "human", "content": "做一个待办清单"}]
WROTE = {"role": "ai", "content": "", "reasoning": "先写界面", "tool_calls": [{"name": "write_file", "args": {"content": "a\nb"}}]}


def made(at, seconds=2, **fields):
    values = {"agent": "alex", "model": "kimi", "status": "ok", "input": ASKED, "tokens_in": 10, "tokens_out": 5}
    values |= {"prompt_hash": "p1", "code_hash": "c1", "created_at": START + timedelta(seconds=at)}
    values |= {"ended_at": START + timedelta(seconds=at + seconds)}
    return ModelCall(**values | fields)


def test_shows_thoughts_and_tool_use():
    text = render([made(0, output=WROTE)])
    assert "## 1. alex · ok · 2.0 秒 · 输入 10 / 输出 5 token" in text
    for part in ("你是 Alex", "做一个待办清单", "先写界面", "write_file", "a\nb", "kimi", "p1", "c1"):
        assert part in text


def test_repeats_nothing_the_agent_was_sent_before():
    result = {"role": "tool", "content": "已写入"}
    text = render([made(0, output=WROTE), made(3, input=[*ASKED, WROTE, result], output={"role": "ai", "content": "完成"})])
    assert text.count("做一个待办清单") == text.count("先写界面") == 1
    assert "已写入" in text and "前 3 条和上次相同" in text


def test_another_agent_starts_from_scratch():
    text = render([made(0, output=WROTE), made(3, agent="tina", output=WROTE)])
    assert text.count("做一个待办清单") == 2


def test_shows_errors_and_calls_that_never_ended():
    text = render([made(0, status="error", error="TimeoutError"), made(3, status="running", ended_at=None)])
    assert "TimeoutError" in text and "## 2. alex · running" in text and text.count("没有输出") == 2
