import httpx
import pytest
from fastapi import Depends, FastAPI
from sqlalchemy import func, select

from app.models import Project, Session
from app.session import NotFound, current_session, owned_project


@pytest.fixture
def client(db):
    app = FastAPI()

    @app.get("/me")
    async def me(session: Session = Depends(current_session)):
        return session.id

    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="https://app.test")


async def test_cookie_created_once(client, db, settings):
    settings.cookie_secure = True
    first = await client.get("/me")
    cookie = first.headers["set-cookie"]
    assert "HttpOnly" in cookie and "samesite=lax" in cookie.lower() and "Secure" in cookie
    second = await client.get("/me")
    assert second.json() == first.json()
    assert "set-cookie" not in second.headers
    assert await db.scalar(select(func.count()).select_from(Session)) == 1


async def test_plain_http_cookie_is_not_secure(client):
    assert "Secure" not in (await client.get("/me")).headers["set-cookie"]


async def test_unknown_cookie_gets_new_session(client):
    client.cookies.set("sid", "forged")
    response = await client.get("/me")
    assert response.json() != "forged" and "set-cookie" in response.headers


async def test_other_session_gets_404(db, project, owner):
    stranger = Session()
    db.add(stranger)
    await db.commit()
    assert (await owned_project(db, owner, project.id)).id == project.id
    for session, project_id in ((stranger, project.id), (owner, "missing")):
        with pytest.raises(NotFound):
            await owned_project(db, session, project_id)


async def test_example_is_readable(db, owner):
    example = Project(session_id=None, title="示例", is_example=True)
    db.add(example)
    await db.commit()
    assert (await owned_project(db, owner, example.id)).is_example
