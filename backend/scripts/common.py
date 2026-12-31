"""What the evaluation scripts share."""

import asyncio
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # Only installed for evaluations, but the tests import this too.
    from playwright.async_api import Browser, Page

EVALS = Path(__file__).resolve().parents[2] / "evals"
RUN_CHECKS = """async ([checks, js, css]) => {
  const { runChecks } = await import('/src/preview/checks.ts')
  return runChecks(checks, js, css, new AbortController().signal)
}"""


def commit() -> str:
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=EVALS, capture_output=True, text=True, check=True).stdout.strip()

    changed = git("status", "--porcelain", "--", "../backend/app", "../frontend/src", "../builder")
    return git("rev-parse", "--short", "HEAD") + (" 加未提交的修改" if changed else "")


async def open_page(browser: "Browser", url: str) -> "Page":
    """A page of its own visitor, because a page in the background does not run its tests."""
    context = await browser.new_context(viewport={"width": 1280, "height": 800}, locale="zh-CN")
    page = await context.new_page()
    page.set_default_timeout(20_000)
    await page.goto(url, wait_until="networkidle")
    return page


class Budget:
    """Lets work start only if the money would last even if everything under way turned out expensive."""

    def __init__(self, limit: float):
        self.limit, self.spent, self.reserved, self.running = limit, 0.0, 0.0, 0
        self._changed = asyncio.Condition()

    async def enter(self, most: float) -> bool:
        """Asks for `most`. Waits for running work if that may leave enough. False means there is no money for this."""

        def fits() -> bool:
            return self.spent + self.reserved + most <= self.limit

        async with self._changed:
            await self._changed.wait_for(lambda: fits() or not self.running)
            if not fits():
                return False
            self.running += 1
            self.reserved += most
            return True

    async def leave(self, most: float, cost: float) -> None:
        async with self._changed:
            self.running -= 1
            self.reserved = self.reserved - most if self.running else 0.0
            self.spent += cost
            self._changed.notify_all()
