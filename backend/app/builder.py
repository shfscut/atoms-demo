import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path

Files = dict[str, str]

SCRIPT = Path(__file__).resolve().parents[2] / "builder" / "build.mjs"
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


async def build(files: Files) -> BuildResult:
    if len(files) > MAX_FILES:
        return _failed(f"文件太多：{len(files)} 个，最多 {MAX_FILES} 个")
    if sum(len(code.encode()) for code in files.values()) > MAX_BYTES:
        return _failed("文件总大小超过 500 KB")

    process = await asyncio.create_subprocess_exec(
        "node",
        str(SCRIPT),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={"PATH": os.environ["PATH"]},
    )
    try:
        payload = json.dumps({"files": files}).encode()
        stdout, _ = await asyncio.wait_for(process.communicate(payload), TIMEOUT)
    except TimeoutError:
        return _failed("打包超时")
    finally:
        # Also reached on cancellation, when the user stops the run.
        if process.returncode is None:
            process.kill()
            await process.wait()

    if process.returncode != 0:
        return _failed("打包工具异常退出")
    output = json.loads(stdout)
    if not output["ok"]:
        return _failed("\n".join(output["errors"]))
    return BuildResult(ok=True, js=output["js"], css=output["css"])
