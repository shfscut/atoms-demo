import httpx
import pytest
import pytest_asyncio

from app import main
from app.main import create_app


@pytest.fixture
def dist(tmp_path, monkeypatch):
    (tmp_path / "dist" / "assets").mkdir(parents=True)
    (tmp_path / "dist" / "index.html").write_text("<title>首页</title>")
    (tmp_path / "dist" / "assets" / "app-1.js").write_text("js")
    (tmp_path / "secret.txt").write_text("secret")
    monkeypatch.setattr(main, "DIST", tmp_path / "dist")


@pytest_asyncio.fixture
async def client(dist, db):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(create_app()), base_url="http://test") as client:
        yield client


@pytest.mark.parametrize("path", ["/", "/p/abc123", "/p/example-snake?x=1"])
async def test_pages_get_the_app(client, path):
    response = await client.get(path)
    assert response.status_code == 200 and "首页" in response.text
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"  # Otherwise a new release stays unseen.


async def test_assets_are_cached(client):
    response = await client.get("/assets/app-1.js")
    assert response.text == "js" and "immutable" in response.headers["cache-control"]
    assert (await client.get("/assets/old.js")).status_code == 404


async def test_unknown_api_path_is_a_json_404(client):
    for path in ("/api/nope", "/api"):
        response = await client.get(path)
        assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found")


@pytest.mark.parametrize("path", ["/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt"])
async def test_files_outside_the_build_are_not_served(client, path):
    assert "secret" not in (await client.get(path)).text


async def test_healthz_needs_the_database(client, monkeypatch):
    assert (await client.get("/healthz")).status_code == 200

    def broken():
        raise OSError("down")

    monkeypatch.setattr(main, "session_factory", broken)
    assert (await client.get("/healthz")).status_code == 503


async def test_starts_without_a_frontend_build(tmp_path, monkeypatch, db):
    monkeypatch.setattr(main, "DIST", tmp_path / "none")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(create_app()), base_url="http://test") as client:
        assert (await client.get("/healthz")).status_code == 200
