"""Shows what the models were sent and what they answered in a run, as Markdown.

    uv run python -m app.show_calls RUN_ID > calls.md
"""

import asyncio
import json
import sys

from sqlalchemy import select

from app.db import session_factory
from app.models import ModelCall

FENCE = "~~~~"  # The messages contain Markdown with fences of their own.


def _message(message: dict) -> str:
    parts = [f"**{message['role']}**"]
    if thoughts := message.get("reasoning"):
        parts.append(f"思考：\n{FENCE}\n{thoughts}\n{FENCE}")
    if message["content"]:
        parts.append(f"{FENCE}\n{message['content']}\n{FENCE}")
    for call in message.get("tool_calls", []) + message.get("invalid_tool_calls", []):
        args = call["args"] if isinstance(call["args"], dict) else {"无法解析的参数": call["args"]}
        shown = "\n".join(f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}" for k, v in args.items())
        parts.append(f"调用工具 {call['name']}：\n{FENCE}\n{shown}\n{FENCE}")
    return "\n\n".join(parts)


def render(calls: list[ModelCall]) -> str:
    """An agent is sent the whole conversation every time. Only what is new is shown."""
    known: dict[str, list[dict]] = {}
    sections = []
    for number, call in enumerate(calls, 1):
        title = f"## {number}. {call.agent} · {call.status}"
        if call.ended_at:
            title += f" · {(call.ended_at - call.created_at).total_seconds():.1f} 秒"
        title += f" · 输入 {call.tokens_in} / 输出 {call.tokens_out} token"
        before = known.get(call.agent, [])
        same = len(before) if call.input[: len(before)] == before else 0
        parts = [title, f"模型 {call.model}，提示词 {call.prompt_hash}，代码 {call.code_hash}，{call.created_at:%Y-%m-%d %H:%M:%S} UTC"]
        if call.error:
            parts.append(f"错误：{call.error}")
        parts.append(f"### 输入（前 {same} 条和上次相同）" if same else "### 输入")
        parts += map(_message, call.input[same:])
        parts.append("### 输出")
        parts.append(_message(call.output) if call.output else "没有输出")
        known[call.agent] = call.input + ([call.output] if call.output else [])
        sections.append("\n\n".join(parts))
    return "\n\n".join(sections) + "\n"


async def calls_of(run_id: str) -> list[ModelCall]:
    async with session_factory()() as db:
        query = select(ModelCall).where(ModelCall.run_id == run_id).order_by(ModelCall.created_at)
        return list(await db.scalars(query))


async def main(run_id: str) -> None:
    if not (calls := await calls_of(run_id)):
        sys.exit("No calls are stored for this run")
    print(render(calls))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
