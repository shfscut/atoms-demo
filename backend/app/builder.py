import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path

Files = dict[str, str]

SCRIPTS = Path(__file__).resolve().parents[2] / "builder"
TIMEOUT = 30.0
MAX_FILES = 40
MAX_BYTES = 500_000
MAX_ERROR = 3000


@dataclass
class BuildResult:
    ok: bool
    js: str = ""
    css: str = ""
    error: str | None = None


def _failed(error: str) -> BuildResult:
    return BuildResult(ok=False, error=error[:MAX_ERROR])


async def _run_node(script: str, payload: dict) -> dict | None:
    """Runs one of our scripts with JSON in and out. Returns None if it crashed."""
    process = await asyncio.create_subprocess_exec(
        "node",
        str(SCRIPTS / script),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={"PATH": os.environ["PATH"]},
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(json.dumps(payload).encode()), TIMEOUT)
    finally:
        # Also reached on cancellation, when the user stops the run.
        if process.returncode is None:
            process.kill()
            await process.wait()
    return json.loads(stdout) if process.returncode == 0 else None


async def build(files: Files, types: bool = True) -> BuildResult:
    """Checks and bundles the app. `types` also runs the TypeScript checker."""
    if len(files) > MAX_FILES:
        return _failed(f"文件太多：{len(files)} 个，最多 {MAX_FILES} 个")
    if sum(len(code.encode()) for code in files.values()) > MAX_BYTES:
        return _failed("文件总大小超过 500 KB")
    try:
        output = await _run_node("build.mjs", {"files": files, "types": types})
    except TimeoutError:
        return _failed("打包超时")
    if output is None:
        return _failed("打包工具异常退出")
    if not output["ok"]:
        return _failed("\n".join(output["errors"]))
    return BuildResult(ok=True, js=output["js"], css=output["css"])


async def break_app(files: Files, strategy: str) -> Files | None:
    """Damages App.tsx so that it still builds but crashes. Returns None if the strategy does not fit the app."""
    app = files.get("/src/App.tsx")
    output = app and await _run_node("breaker.mjs", {"source": app, "strategy": strategy})
    return files | {"/src/App.tsx": output["source"]} if output and output["source"] else None
