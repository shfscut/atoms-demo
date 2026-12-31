"""Stores every call to a model with all that went in and came out, so that a bad result can be explained later."""

import asyncio
import hashlib
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import LLMResult
from sqlalchemy import delete, update

from app.config import get_settings
from app.db import session_factory
from app.models import ModelCall

log = logging.getLogger(__name__)

APP = Path(__file__).resolve().parents[1]

_caller: ContextVar[tuple[str | None, str] | None] = ContextVar("caller", default=None)


@contextmanager
def tracing(run_id: str | None, agent: str) -> Iterator[None]:
    """Stores the calls made inside, also by tasks started there. A call outside of a run has no run id."""
    token = _caller.set((run_id, agent))
    try:
        yield
    finally:
        _caller.reset(token)


@lru_cache
def code_hash() -> str:
    """Names this state of the backend. Unlike a commit, it is right for uncommitted code and known in the image."""
    digest = hashlib.sha256()
    for path in sorted(APP.rglob("*.py")):
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def _plain(message: BaseMessage) -> dict:
    data = {"role": message.type, "content": message.text}
    if isinstance(message, AIMessage):
        data |= {
            "reasoning": message.additional_kwargs.get("reasoning_content"),
            "tool_calls": [{"name": c["name"], "args": c["args"]} for c in message.tool_calls],
            "invalid_tool_calls": [{"name": c["name"], "args": c["args"]} for c in message.invalid_tool_calls],
        }
    return {key: value for key, value in data.items() if value or key in ("role", "content")}


def _answer(response: LLMResult | None) -> AIMessage | None:
    """The answer, or as much of it as had arrived before an error."""
    for generations in response.generations if response else []:
        for generation in generations:
            message = getattr(generation, "message", None)
            if isinstance(message, AIMessage) and (_plain(message).keys() - {"role", "content"} or message.text):
                return message
    return None


class Recorder(AsyncCallbackHandler):
    """LangChain logs an error raised here and goes on, so a user never loses an app because storing failed."""

    async def on_chat_model_start(self, serialized, messages, *, run_id: UUID, metadata=None, **kwargs) -> None:
        if not (caller := _caller.get()):
            return
        sent = [_plain(m) for m in messages[0]]
        instructions = "\n".join(m["content"] for m in sent if m["role"] == "system")
        async with session_factory()() as db:
            db.add(
                ModelCall(
                    id=run_id.hex,
                    run_id=caller[0],
                    agent=caller[1],
                    model=(metadata or {}).get("ls_model_name", ""),
                    input=sent,
                    prompt_hash=hashlib.sha256(instructions.encode()).hexdigest()[:12],
                    code_hash=code_hash(),
                )
            )
            await db.commit()

    async def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs) -> None:
        await self._close(run_id, "ok", response)

    async def on_llm_error(self, error: BaseException, *, run_id: UUID, response=None, **kwargs) -> None:
        text = f"{type(error).__name__}: {error}".removesuffix(": ")
        await self._close(run_id, "error", response, error=text[:2000])

    async def _close(self, run_id: UUID, status: str, response: LLMResult | None, **values) -> None:
        if not _caller.get():
            return
        if answer := _answer(response):
            used = answer.usage_metadata or {}
            values |= {
                "output": _plain(answer),
                "tokens_in": used.get("input_tokens", 0),
                "tokens_out": used.get("output_tokens", 0),
            }
        async with session_factory()() as db:
            values |= {"status": status, "ended_at": datetime.now(UTC)}
            await db.execute(update(ModelCall).where(ModelCall.id == run_id.hex).values(**values))
            await db.commit()


async def delete_old() -> None:
    """They hold what visitors typed, and are of no use for long."""
    limit = datetime.now(UTC) - timedelta(days=get_settings().keep_model_calls_days)
    async with session_factory()() as db:
        await db.execute(delete(ModelCall).where(ModelCall.created_at < limit))
        await db.commit()


async def delete_old_daily() -> None:
    while True:
        try:
            await delete_old()
        except Exception:
            log.exception("Old model calls could not be deleted")
        await asyncio.sleep(24 * 60 * 60)
