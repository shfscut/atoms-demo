"""Saves a generated project as an example: uv run python -m scripts.export_example PROJECT_ID KEY TITLE"""

import asyncio
import json
import sys

from sqlalchemy import select

from app.db import session_factory
from app.models import Message, Run, RunEvent, Version
from app.seed import EXAMPLES


async def main(project_id: str, key: str, title: str) -> None:
    async with session_factory()() as db:
        [version] = await db.scalars(select(Version).where(Version.project_id == project_id))  # Exactly one.
        assert version.status == "ok", "The version has not been verified"
        run = await db.get(Run, version.run_id)
        reply = await db.scalar(select(Message.content).where(Message.run_id == run.id, Message.role == "alex"))
        rows = await db.scalars(select(RunEvent).where(RunEvent.run_id == run.id).order_by(RunEvent.seq))
        events = [{"type": e.type, "data": e.data | ({"id": ""} if e.type == "version" else {})} for e in rows]
    example = {
        "key": key,
        "title": title,
        "prompt": run.prompt,
        "reply": reply,
        "files": version.files,
        "events": events,
    }
    EXAMPLES.mkdir(exist_ok=True)
    (EXAMPLES / f"{key}.json").write_text(json.dumps(example, ensure_ascii=False, indent=2) + "\n")


asyncio.run(main(*sys.argv[1:]))
