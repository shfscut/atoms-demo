"""Has Tina test an example that was made without her, and adds what really happened to its record.

    uv run --group eval python -m scripts.test_example mortgage

Needs `pnpm dev` running for the page that runs the tests. Saves nothing unless every test passes.
"""

import asyncio
import json
import sys

from playwright.async_api import async_playwright

from app.agents.tina import run_tina
from app.builder import build
from app.limits import cost_cny
from app.seed import EXAMPLES
from scripts.common import RUN_CHECKS, open_page


async def main(key: str) -> None:
    path, spent = EXAMPLES / f"{key}.json", []
    example = json.loads(path.read_text())
    files = {name: text for name, text in example["files"].items() if name != "/TESTS.json"}
    source = {name: text for name, text in files.items() if name.startswith("/src/")}
    written = await run_tina(files["/SPEC.md"], source, None, lambda model, usage: spent.append(cost_cny(usage, model)))
    checks = written.checklist.model_dump(exclude_defaults=True)["checks"]
    built = await build(files)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome")
        page = await open_page(browser, "http://localhost:5173")
        ran = await page.evaluate(RUN_CHECKS, [checks, built.js, built.css])
        await browser.close()
    results = [{"name": check["name"], **result} for check, result in zip(checks, ran)]
    print(f"{sum(spent):.2f} 元", json.dumps(results, ensure_ascii=False, indent=1), written.checklist.manual)
    if not all(r["ok"] for r in results):
        sys.exit("Not saved")
    step = {"agent": "tina", "path": "/TESTS.json"}
    tests = {"version_id": "", "count": len(checks)}
    record = [
        {"type": "step", "data": step | {"action": "start"}},
        {"type": "step", "data": step | {"action": "tests"}},
        {"type": "tests", "data": tests | {"state": "start"}},
        {"type": "tests", "data": tests | {"state": "done", "results": results, "manual": written.checklist.manual}},
    ]
    events = [e for e in example["events"] if e["type"] != "tests" and e["data"].get("agent") != "tina"]
    at = next(i for i, e in enumerate(events) if e["type"] == "message")
    example["events"] = events[:at] + record + events[at:]
    example["files"] = files | {"/TESTS.json": written.checklist.model_dump_json(exclude_defaults=True)}
    path.write_text(json.dumps(example, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
