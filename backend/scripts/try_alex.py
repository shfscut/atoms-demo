"""Runs Alex once against the configured model: uv run python -m scripts.try_alex "做一个番茄钟" """

import asyncio
import sys
import time

from app.agents.alex import AlexTask, run_alex
from app.builder import build


async def main() -> None:
    start = time.monotonic()

    async def on_step(action: str, path: str) -> None:
        print(f"{time.monotonic() - start:6.1f}s  {action} {path}", flush=True)

    result = await run_alex(AlexTask("generate", sys.argv[1], {}), on_step, lambda model, usage: None)
    built = await build(result.files)
    print(f"\n{result.reply}\n{result.usage}\n{len(result.files)} 个文件，{time.monotonic() - start:.0f} 秒")
    print("BUILD OK" if built.ok else f"BUILD FAILED\n{built.error}")


asyncio.run(main())
