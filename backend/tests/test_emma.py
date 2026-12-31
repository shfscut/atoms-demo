import pytest
from langchain_core.messages import AIMessage

from app.agents import llm
from app.agents.emma import run_emma
from app.agents.llm import ModelUnavailable, Usage
from tests.test_alex import fake, status_error, text_of

SPEC = "# 番茄钟\n\n## 目标\n专注\n\n## 关键决定\n- 25 分钟：用户要求"


@pytest.fixture
def run(monkeypatch):
    async def _run(main, prompt="做一个番茄钟", spec=None, history=(), fallback=None):
        monkeypatch.setattr(llm, "make_llm", lambda which: main if which == "main" else fallback)
        usage = []
        result = await run_emma(prompt, spec, list(history), lambda model, u: usage.append((model, u)))
        return result, usage

    return _run


def reply(text):
    return AIMessage(text, usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})


def sent(model):
    return "\n".join(text_of(messages) for messages in model.seen)


async def test_generate_returns_spec(run):
    model = fake(reply(f"```markdown\n{SPEC}\n```"))
    result, usage = await run(model)
    assert result.spec == SPEC
    assert result.usage == Usage(10, 5, 0)
    assert usage == [("fake", Usage(10, 5, 0))]
    prompt = sent(model)
    for title in ("目标", "功能清单", "主要交互", "界面风格", "验收点", "不做什么", "关键决定"):
        assert f"## {title}" in prompt
    assert "单位" in prompt  # She once chose 10,000 yuan for a monthly payment.
    assert "不超过一页" in prompt and "（假设）" in prompt and "做一个番茄钟" in prompt
    assert "NO_CHANGE" not in prompt


@pytest.mark.parametrize("text", ["NO_CHANGE", " `NO_CHANGE`。\n"])
async def test_no_change(run, text):
    result, _ = await run(fake(reply(text)), "怎么暂停？", SPEC)
    assert result.spec is None


async def test_edit_keeps_decisions(run):
    model = fake(reply(SPEC + "\n- 蓝色"))
    result, _ = await run(model, "改成蓝色", SPEC, [("user", "做一个番茄钟"), ("alex", "做好了")])
    assert result.spec.endswith("蓝色")
    prompt = sent(model)
    assert SPEC in prompt and "做好了" in prompt and "改成蓝色" in prompt
    assert "保留已有的“关键决定”" in prompt and "NO_CHANGE" in prompt


async def test_edit_without_a_spec_writes_one(run):
    model = fake(reply(SPEC))
    result, _ = await run(model, "改成蓝色", None, [("user", "做一个番茄钟")])
    assert result.spec == SPEC
    assert "user: 做一个番茄钟" in sent(model)


async def test_outage_uses_the_fallback(run):
    result, usage = await run(fake(status_error(503)), fallback=fake(reply(SPEC), name="other"))
    assert result.spec == SPEC and usage[0][0] == "other"
    with pytest.raises(ModelUnavailable):
        await run(fake(status_error(503)), fallback=fake(status_error(500)))


async def test_empty_answer_counts_as_unavailable(run):
    with pytest.raises(ModelUnavailable):
        await run(fake(reply("  ")))
