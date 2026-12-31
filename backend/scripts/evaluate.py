"""Measures how well the agents work, by using the product like a visitor would, in headless Chrome.

    uv run --group eval python -m scripts.evaluate --budget 15 [--repeat 2] [--only todo,snake] [--frames DIR]
    uv run --group eval python -m scripts.evaluate --recheck ../evals/results/FILE.json

Every case is generated, changed through the chat and, for some, broken on purpose and repaired. After each stage the
app also has to pass the checks in evals/cases.json. They are written by hand and the agents never see them, so the
agents do not grade their own work.

Needs the backend, with the same DATABASE_URL, and `pnpm dev` running. It calls the real model and costs money: a stage
only starts if the budget would last even for an expensive one. Repeated runs also need a higher RUNS_PER_IP.

A failed check can also mean that the check is wrong. After correcting it in evals/cases.json, --recheck judges the
last version of the same apps again. That is free, but needs the database they were made in.

What the models said in a run that went wrong is saved to evals/calls, to find out why.
"""

import argparse
import asyncio
import json
import re
import time
from datetime import datetime
from pathlib import Path

from playwright.async_api import Page, async_playwright
from sqlalchemy import select

from app.db import session_factory
from app.models import ACTIVE, Project, Run, RunEvent, Version
from app.show_calls import calls_of, render
from scripts.common import EVALS, RUN_CHECKS, Budget, commit, open_page

STAGE_TIMEOUT = 1500
STAGE_COST = {"generate": 1.6, "edit": 1.2, "break": 0.5}  # CNY. The most each has cost so far, or a little more.
CURRENT_APP = """async projectId => {
  const project = await (await fetch(`/api/projects/${projectId}`)).json()
  if (!project.current_version_id) return null
  const { js, css } = await (await fetch(`/api/versions/${project.current_version_id}`)).json()
  return [js, css]
}"""


def summarize(run: Run, events: list[RunEvent]) -> dict:
    """What happened in a run, from its stored events."""
    errors = [e.data["kind"] for e in events if e.type == "error"]
    tests = [e.data for e in events if e.type == "tests" and e.data["state"] == "done"]
    usable = next((e.created_at for e in events if e.type == "version" and e.data["status"] == "ok"), None)
    return {
        "status": run.status,
        "reason": run.end_reason,
        "seconds": round((events[-1].created_at - run.created_at).total_seconds()),
        "seconds_until_usable": usable and round((usable - run.created_at).total_seconds()),
        "cost_cny": round(float(run.cost_cny), 2),
        "tokens": [run.tokens_in, run.tokens_out],
        "model": run.model,
        "errors": errors,
        "own_tests": [
            {"count": t["count"], "failed": [f"{r['name']}：{r['detail'].splitlines()[0]}" for r in t["results"] if not r["ok"]]}
            | ({} if t["results"] or not t["count"] else {"not_run": True})
            for t in tests
        ],
    }


class Evaluation:
    def __init__(self, url: str, budget: float, frames: Path | None, generate_only: bool):
        self.url, self.frames, self.generate_only = url, frames, generate_only
        self.budget = Budget(budget)
        self.versions: dict[str, set[str]] = {}  # What was measured: the code, the instructions and the models.

    async def finished(self, page: Page, project_id: str, known: set[str], film: str | None) -> tuple[dict, list[Run]]:
        """Waits until the run that is not `known` yet has ended, with the page open as for a visitor.

        Returns what happened and the runs, because an app that crashes later starts another one by itself.
        """
        end, shots = time.monotonic() + STAGE_TIMEOUT, 0
        while time.monotonic() < end:
            async with session_factory()() as db:
                runs = list(await db.scalars(select(Run).where(Run.project_id == project_id).order_by(Run.created_at)))
                new = [r for r in runs if r.id not in known]
                if new and all(r.status not in ACTIVE for r in runs):
                    events = list(await db.scalars(select(RunEvent).where(RunEvent.run_id == new[0].id).order_by(RunEvent.seq)))
                    known.update(r.id for r in new)
                    return summarize(new[0], events) | ({"followed_by": len(new) - 1} if len(new) > 1 else {}), new
            if film and self.frames:
                await page.screenshot(path=self.frames / f"{film}-{shots:03}.png")
                shots += 1
            await asyncio.sleep(1)
        raise TimeoutError(f"{project_id} did not finish")

    async def check(self, page: Page, project_id: str, checks: list[dict]) -> list[dict]:
        if app := await page.evaluate(CURRENT_APP, project_id):
            results = await page.evaluate(RUN_CHECKS, [checks, *app])
        else:
            results = [{"ok": False, "detail": "没有可用的版本"}] * len(checks)
        return [{"name": c["name"], "ok": r["ok"]} | ({} if r["ok"] else {"detail": r["detail"]}) for c, r in zip(checks, results)]

    async def explain(self, name: str, runs: list[Run], outcome: dict) -> None:
        """Notes what was measured, and saves the model calls if anything went wrong."""
        calls = [call for run in runs for call in await calls_of(run.id)]
        for call in calls:
            for key, value in (("code", call.code_hash), ("models", call.model), (f"prompt_{call.agent}", call.prompt_hash)):
                self.versions.setdefault(key, set()).add(value)
        if outcome["status"] != "succeeded" or outcome["errors"] or not all(c["ok"] for c in outcome["checks"]):
            (EVALS / "calls").mkdir(exist_ok=True)
            (EVALS / "calls" / f"{datetime.now():%Y-%m-%d-%H%M}-{name}.md").write_text(render(calls))

    async def case(self, browser, case: dict, attempt: int, slots: asyncio.Semaphore) -> dict:
        result = {"key": case["key"], "attempt": attempt, "stages": {}}
        name = f"{case['key']}-{attempt}"
        async with slots:
            page = await open_page(browser, self.url)
            known: set[str] = set()

            async def stage(kind: str, start, checks: list[dict]) -> bool:
                if not await self.budget.enter(STAGE_COST[kind]):
                    result["stages"][kind] = {"skipped": "budget"}
                    return False
                cost = STAGE_COST[kind]  # Until it is known.
                try:
                    await start()
                    if "project_id" not in result:
                        await page.wait_for_url(re.compile(r"/p/\w+$"))
                        result["project_id"] = page.url.rsplit("/", 1)[1]
                    outcome, runs = await self.finished(page, result["project_id"], known, name if kind == "break" else None)
                    cost = sum(float(r.cost_cny) for r in runs)
                finally:
                    await self.budget.leave(STAGE_COST[kind], cost)
                outcome["checks"] = await self.check(page, result["project_id"], checks)
                result["stages"][kind] = outcome
                await self.explain(f"{name}-{kind}", runs, outcome)
                passed = sum(c["ok"] for c in outcome["checks"])
                print(f"{name:12} {kind:9} {outcome['status']:10} {passed}/{len(checks)}  {outcome['seconds']}s "
                      f"{outcome['cost_cny']}元 错误:{outcome['errors']}  累计 {self.budget.spent:.1f}元", flush=True)
                return outcome["status"] == "succeeded"

            async def generate():
                await page.get_by_label("描述你想要的应用").fill(case["prompt"])
                await page.get_by_role("button", name="开始生成").click()

            async def edit():
                await page.get_by_label("输入修改要求").fill(case["edit"])
                await page.get_by_role("button", name="发送").click()

            async def damage():
                await page.get_by_role("button", name="弄坏它").click()

            try:
                if await stage("generate", generate, case["checks"]) and not self.generate_only:
                    await stage("edit", edit, case["checks"] + case["edit_checks"])
                    if case["break"]:
                        await stage("break", damage, case["checks"] + case["edit_checks"])
            except Exception as error:  # One broken case should not lose the others.
                result["harness_error"] = f"{type(error).__name__}: {error}"[:500]
                print(name, result["harness_error"], flush=True)
            if self.frames:
                await page.screenshot(path=self.frames / f"{name}-final.png")
            await page.context.close()
        return result


async def recheck(path: Path, url: str) -> None:
    """Judges the apps of an earlier evaluation by the present checks, and saves it next to the first judgement."""
    report, cases = json.loads(path.read_text()), {c["key"]: c for c in json.loads((EVALS / "cases.json").read_text())}
    slots = asyncio.Semaphore(6)

    async def judge(browser, result: dict) -> dict:
        stage, outcome = list(result["stages"].items())[-1]
        case = cases[result["key"]]
        checks = case["checks"] + ([] if stage == "generate" else case["edit_checks"])
        async with session_factory()() as db:
            project = await db.get(Project, result["project_id"])
            version = await db.get(Version, project.current_version_id)
        async with slots:
            page = await open_page(browser, url)
            now = await page.evaluate(RUN_CHECKS, [checks, version.js, version.css])
            await page.context.close()
        before = {c["name"]: c["ok"] for c in outcome["checks"]}
        changed = [c["name"] for c, r in zip(checks, now) if r["ok"] != before.get(c["name"])]
        failed = [f"{c['name']}：{r['detail'].splitlines()[0]}" for c, r in zip(checks, now) if not r["ok"]]
        return {k: result[k] for k in ("key", "attempt")} | {"stage": stage, "count": len(checks), "failed": failed, "changed": changed}

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome")
        results = await asyncio.gather(*(judge(browser, r) for r in report["results"] if "project_id" in r))
        await browser.close()
    for result in results:
        if result["failed"] or result["changed"]:
            print(result)
    count, failed = sum(r["count"] for r in results), sum(len(r["failed"]) for r in results)
    print(f"{len(results)} 个应用，{count - failed}/{count} 项通过")
    path.with_name(f"{path.stem}-recheck.json").write_text(json.dumps(results, ensure_ascii=False, indent=1) + "\n")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:5173")
    todo = parser.add_mutually_exclusive_group(required=True)
    todo.add_argument("--budget", type=float, help="CNY")
    todo.add_argument("--recheck", type=Path, metavar="FILE")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--only", default="")
    parser.add_argument("--generate-only", action="store_true")
    parser.add_argument("--frames", type=Path, help="Where to put screenshots")
    args = parser.parse_args()
    if args.recheck:
        return await recheck(args.recheck, args.url)
    cases = json.loads((EVALS / "cases.json").read_text())
    if args.only:
        cases = [c for c in cases if c["key"] in args.only.split(",")]
    if args.frames:
        args.frames.mkdir(parents=True, exist_ok=True)
    evaluation, slots = Evaluation(args.url, args.budget, args.frames, args.generate_only), asyncio.Semaphore(3)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome")
        results = await asyncio.gather(
            *(evaluation.case(browser, c, n, slots) for n in range(1, args.repeat + 1) for c in cases)
        )
        await browser.close()
    path = EVALS / "results" / f"{datetime.now():%Y-%m-%d-%H%M}.json"
    versions = {key: sorted(values) for key, values in sorted(evaluation.versions.items())}
    report = {"commit": commit(), "versions": versions, "spent_cny": round(evaluation.budget.spent, 2), "results": results}
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    print(path)


if __name__ == "__main__":
    asyncio.run(main())
