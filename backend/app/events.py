"""Run events: stored first, then pushed to whoever is watching the run."""

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import session_factory
from app.models import ACTIVE, Run, RunEvent

HEARTBEAT = 15.0

_watchers: dict[str, set[asyncio.Queue[RunEvent]]] = defaultdict(set)


async def add(db: AsyncSession, run_id: str, type: str, data: dict) -> RunEvent:
    """Stores an event in the caller's transaction. Call publish() after committing.

    A run has one writer at a time: its own task, or stop() once that task has ended.
    """
    latest = await db.scalar(select(func.max(RunEvent.seq)).where(RunEvent.run_id == run_id))
    event = RunEvent(run_id=run_id, seq=(latest or 0) + 1, type=type, data=data)
    db.add(event)
    await db.flush()
    return event


def publish(*events: RunEvent) -> None:
    for event in events:
        for queue in _watchers.get(event.run_id, ()):
            queue.put_nowait(event)


async def emit(run_id: str, type: str, data: dict) -> int:
    async with session_factory()() as db:
        event = await add(db, run_id, type, data)
        await db.commit()
    publish(event)
    return event.seq


async def stream(run_id: str, after: int) -> AsyncIterator[RunEvent | None]:
    """Yields events with seq > after until the run ends. None is a heartbeat."""
    queue: asyncio.Queue[RunEvent] = asyncio.Queue()
    _watchers[run_id].add(queue)  # Subscribe before reading history, so nothing falls in between.
    try:
        async with session_factory()() as db:
            active = await db.scalar(select(Run.status.in_(ACTIVE)).where(Run.id == run_id))
            history = list(
                await db.scalars(
                    select(RunEvent).where(RunEvent.run_id == run_id, RunEvent.seq > after).order_by(RunEvent.seq)
                )
            )
        for event in history:
            after = event.seq
            yield event
            if event.type == "done":
                return
        if not active:
            return
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), HEARTBEAT)
            except TimeoutError:
                yield None
                continue
            if event.seq > after:
                after = event.seq
                yield event
                if event.type == "done":
                    return
    finally:
        _watchers[run_id].discard(queue)
        if not _watchers[run_id]:
            del _watchers[run_id]
