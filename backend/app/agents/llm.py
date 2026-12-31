import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

import openai
from langchain_core.messages import AIMessage
from langchain_deepseek import ChatDeepSeek

from app.agents.trace import Recorder
from app.config import get_settings

log = logging.getLogger(__name__)


class ModelUnavailable(Exception):
    """Neither the main nor the fallback model could answer."""


@dataclass(frozen=True)
class Usage:
    input: int = 0
    output: int = 0
    cached: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(self.input + other.input, self.output + other.output, self.cached + other.cached)

    @classmethod
    def of(cls, message: AIMessage) -> "Usage":
        u = message.usage_metadata
        if not u:
            return cls()
        return cls(u["input_tokens"], u["output_tokens"], (u.get("input_token_details") or {}).get("cache_read") or 0)


OnUsage = Callable[[str, Usage], None]  # model name, tokens


class ReasoningChat(ChatDeepSeek):
    """Sends `reasoning_content` back to the API.

    Kimi and DeepSeek require it in multi-turn tool use. langchain-deepseek reads it but drops it from requests.
    """

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        messages = self._convert_input(input_).to_messages()
        for message, sent in zip(messages, payload["messages"], strict=True):
            if isinstance(message, AIMessage) and (reasoning := message.additional_kwargs.get("reasoning_content")):
                sent["reasoning_content"] = reasoning
        return payload


def make_llm(which: Literal["main", "fallback"]) -> ReasoningChat | None:
    s = get_settings()
    prefix = "llm_" if which == "main" else "fallback_llm_"
    base_url, api_key, model, effort = (
        getattr(s, prefix + name) for name in ("base_url", "api_key", "model", "reasoning_effort")
    )
    if not (base_url and api_key and model):
        return None
    return ReasoningChat(
        model=model,
        api_key=api_key,
        api_base=base_url,
        streaming=True,
        stream_usage=True,
        timeout=120,
        stream_chunk_timeout=60,  # Kimi sometimes stops in the middle of an answer.
        max_retries=1,
        extra_body={"reasoning_effort": effort} if effort else None,
        callbacks=[Recorder()],
    )


def is_outage(error: Exception) -> bool:
    """True when another provider might succeed: rate limits, account problems, server and network errors."""
    if isinstance(error, openai.APIStatusError):
        return error.status_code in (401, 402, 403, 408, 429) or error.status_code >= 500
    return is_dropped(error)


def is_dropped(error: Exception) -> bool:
    """True when the connection broke or the model fell silent, so that asking again may be enough."""
    return isinstance(error, (openai.APIConnectionError, TimeoutError))


async def with_fallback[T](attempt: Callable[[ReasoningChat], Awaitable[T]]) -> T:
    """Runs the attempt with the main model, and again from the start with the fallback if the main one is down."""
    for which in ("main", "fallback"):
        llm = make_llm(which)
        if llm is None:
            continue
        try:
            return await attempt(llm)
        except Exception as error:
            if not is_outage(error):
                raise
            log.warning("%s model unavailable: %s", which, type(error).__name__)
    raise ModelUnavailable
