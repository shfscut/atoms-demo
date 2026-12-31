"""Measures the tester: does Tina find real bugs, and does she blame apps that are right?

    uv run --group eval python -m scripts.evaluate_tina [--check-only]

evals/tina.json has apps that pass the hand-written checks, and one bug for each. She writes tests for both variants
as in a real run. All her tests also run on the correct app, so a test that fails there is a false alarm, and only one
that passes there and fails on the damaged app has found the bug.

Every app and bug is proven by hand-written checks first; --check-only stops after that and is free. Needs `pnpm dev`
for the page that runs the tests, and the database for the record of the model calls.
"""

import argparse
import asyncio
import json
from datetime import UTC, datetime

from sqlalchemy import select

from app.agents.tina import run_tina
from app.agents.trace import code_hash, tracing
from app.builder import build
from app.db import create_tables, session_factory
from app.limits import cost_cny
from app.models import ModelCall
from app.runs.manager import SPEC, TINA_TIMEOUT
from app.show_calls import render
from scripts.common import EVALS, RUN_CHECKS, commit, open_page


def _failed(names: list[str], results: list[dict]) -> dict[str, str]:
    return {name: f"{name}：{r['detail'].splitlines()[0]}" for name, r in zip(names, results, strict=True) if not r["ok"]}


def verdict(names: list[str], on_correct: list[dict], on_broken: list[dict] | None = None) -> dict:
    wrong = _failed(names, on_correct)
    result = {"count": len(names), "false_alarms": list(wrong.values())}
    if on_broken is not None:
        result["found_by"] = [text for name, text in _failed(names, on_broken).items() if name not in wrong]
    return result


def summarize(results: list[dict]) -> dict:
    sides = [r[side] for r in results for side in ("correct", "broken")]
    return {
        "bugs": len(results),
        "found": sum(bool(r["broken"].get("found_by")) for r in results),
        "tests": sum(s.get("count", 0) for s in sides),
        "false_alarms": sum(len(s.get("false_alarms", [])) for s in sides),
        "unusable": sum("unusable" in s for s in sides),
    }


class Case:
    def __init__(self, case: dict, checks: list[dict]):
        self.key, self.bug, self.checks = case["key"], case["bug"], checks
        self.files = {"correct": case["files"]}
        code = case["files"][self.bug["file"]]
        assert code.count(self.bug["find"]) == 1, f"{self.key}: the bug does not fit the code"
        self.files["broken"] = case["files"] | {self.bug["file"]: code.replace(self.bug["find"], self.bug["replace"])}
        self.built, self.page = {}, None

    async def run(self, checks: list[dict], side: str) -> list[dict]:
        return await self.page.evaluate(RUN_CHECKS, [checks, self.built[side].js, self.built[side].css])

    async def prepare(self, browser, url: str) -> None:
        """Makes sure that the correct app is right and that the bug is one."""
        for side, files in self.files.items():
            self.built[side] = await build(files)
            assert self.built[side].ok, f"{self.key} {side}: {self.built[side].error}"
        self.page = await open_page(browser, url)
        proof = {"name": self.bug["name"], "steps": self.bug["proof"]}
        right = await self.run([*self.checks, proof], "correct")
        assert all(r["ok"] for r in right), f"{self.key} is not correct: {right}"
        [wrong] = await self.run([proof], "broken")
        assert not wrong["ok"], f"{self.key}: the bug does not show"
        print(f"{self.key:10} 正确版通过 {len(right)} 项手写检查；改错版：{self.bug['name']} → {wrong['detail'].splitlines()[0]}", flush=True)

    async def ask(self, side: str, slots: asyncio.Semaphore, spent: list[float]) -> dict:
        files = self.files[side]
        source = {path: code for path, code in files.items() if path != SPEC}
        try:
            async with slots, asyncio.timeout(TINA_TIMEOUT):
                with tracing(None, "tina"):
                    written = await run_tina(files[SPEC], source, None, lambda m, u: spent.append(float(cost_cny(u, m))))
        except TimeoutError:
            return {"unusable": True}
        if written.checklist is None:
            return {"unusable": True}
        tests = written.checklist.model_dump(exclude_defaults=True).get("checks", [])
        return {"tests": tests, "manual": written.checklist.manual}

    async def evaluate(self, slots: asyncio.Semaphore, spent: list[float]) -> dict:
        sides = dict(zip(self.files, await asyncio.gather(*(self.ask(side, slots, spent) for side in self.files))))
        for side, result in sides.items():
            if "unusable" in result:
                continue
            tests = result["tests"]
            on_correct = await self.run(tests, "correct")
            on_broken = await self.run(tests, "broken") if side == "broken" else None
            sides[side] = verdict([t["name"] for t in tests], on_correct, on_broken) | result
        print(f"{self.key:10} {self.bug['name']}：{'发现' if sides['broken'].get('found_by') else '没有发现'}；误报 "
              f"{[a for s in sides.values() for a in s.get('false_alarms', [])]}", flush=True)
        return {"key": self.key, "bug": {k: self.bug[k] for k in ("kind", "name")}, **sides}


async def main() -> None:
    from playwright.async_api import async_playwright  # Not needed by the tests of this file.

    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:5173")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    checks = {case["key"]: case["checks"] for case in json.loads((EVALS / "cases.json").read_text())}
    cases = [Case(case, checks[case["key"]]) for case in json.loads((EVALS / "tina.json").read_text())]
    started, spent = datetime.now(UTC), []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome")
        await asyncio.gather(*(case.prepare(browser, args.url) for case in cases))
        if args.check_only:
            return
        await create_tables()
        slots = asyncio.Semaphore(4)
        results = await asyncio.gather(*(case.evaluate(slots, spent) for case in cases))
        await browser.close()
    async with session_factory()() as db:
        query = select(ModelCall).where(ModelCall.run_id.is_(None), ModelCall.created_at >= started)
        calls = list(await db.scalars(query.order_by(ModelCall.created_at)))
    report = {
        "commit": commit(),
        "code_hash": code_hash(),
        "prompts": {"tina": sorted({c.prompt_hash for c in calls})},
        "models": sorted({c.model for c in calls}),
        "spent_cny": round(sum(spent), 2),
        "summary": summarize(results),
        "results": results,
    }
    name = f"{datetime.now():%Y-%m-%d-%H%M}-tina"
    (EVALS / "results" / f"{name}.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    (EVALS / "calls").mkdir(exist_ok=True)
    (EVALS / "calls" / f"{name}.md").write_text(render(calls))
    print(report["summary"], report["spent_cny"], "元", name)


if __name__ == "__main__":
    asyncio.run(main())
