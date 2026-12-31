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
