import asyncio

import pytest

from app import builder

APP = "export default function App(){return <p className='text-red-500'>hi</p>}"


@pytest.fixture
def no_node(monkeypatch):
    async def fail(*args, **kwargs):
        raise AssertionError("Node must not start")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail)


async def test_build_ok():
    result = await builder.build({"/src/App.tsx": APP})
    assert result.ok and result.error is None
    assert ".text-red-500" in result.css
    assert "createRoot" in result.js


async def test_build_error_is_text():
    result = await builder.build({"/src/App.tsx": "import x from 'axios'; export default () => x"})
    assert not result.ok
    assert "axios" in result.error


async def test_long_error_is_truncated():
    name = "a" * 5000
    result = await builder.build({"/src/App.tsx": f"import x from '{name}'; export default () => x"})
    assert not result.ok
    assert len(result.error) == 3000


async def test_build_timeout(monkeypatch):
    started = []
    real = asyncio.create_subprocess_exec

    async def spy(*args, **kwargs):
        started.append(await real(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    monkeypatch.setattr(builder, "TIMEOUT", 0.01)
    result = await builder.build({"/src/App.tsx": APP})
    assert (result.ok, result.error) == (False, "打包超时")
    assert started[0].returncode is not None


async def test_subprocess_does_not_see_secrets(monkeypatch):
    seen = {}
    real = asyncio.create_subprocess_exec

    async def spy(*args, **kwargs):
        seen.update(kwargs["env"])
        return await real(*args, **kwargs)

    monkeypatch.setenv("LLM_API_KEY", "secret")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    await builder.build({"/src/App.tsx": APP})
    assert set(seen) == {"PATH"}


async def test_rejects_too_many_files(no_node):
    files = {f"/src/f{i}.ts": "" for i in range(40)} | {"/src/App.tsx": APP}
    result = await builder.build(files)
    assert not result.ok and "40" in result.error


async def test_rejects_too_large(no_node):
    result = await builder.build({"/src/App.tsx": APP, "/src/big.ts": "x" * 500_001})
    assert not result.ok and "500 KB" in result.error


async def test_break_app():
    source = "import { useState } from 'react'\nexport default function App() { useState(0); return null }"
    files = {"/src/App.tsx": source, "/src/b.ts": "1", "/SPEC.md": "x"}
    broken = await builder.break_app(files, "hook")
    assert broken["/src/App.tsx"] != source and "useState(0)" in broken["/src/App.tsx"]
    assert {**broken, "/src/App.tsx": source} == files
    assert (await builder.build(broken, types=False)).ok
    assert "useState" in (await builder.build(broken)).error
    assert await builder.break_app({"/src/App.tsx": "export default 1"}, "throw") is None
