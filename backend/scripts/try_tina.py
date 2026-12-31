"""Has Tina write tests for ready-made examples: uv run python -m scripts.try_tina ../examples/todo.json …"""

import asyncio
import json
import sys
import time
from pathlib import Path

from app.agents.tina import run_tina
from app.limits import cost_cny


async def write(path: Path) -> None:
    start, spent = time.monotonic(), []
    files = json.loads(path.read_text())["files"]
    source = {name: code for name, code in files.items() if name.startswith("/src/")}
    result = await run_tina(files["/SPEC.md"], source, None, lambda model, usage: spent.append((model, usage)))
    print(f"\n{path.stem}: {time.monotonic() - start:.0f} 秒，{sum(cost_cny(u, m) for m, u in spent):.2f} 元，{spent}")
    print(result.checklist.model_dump_json(exclude_defaults=True) if result.checklist else "UNUSABLE")


async def main() -> None:
    await asyncio.gather(*(write(Path(name)) for name in sys.argv[1:]))


asyncio.run(main())
