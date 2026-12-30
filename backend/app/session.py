from fastapi import Cookie, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.models import Project, Session

COOKIE = "sid"
ONE_YEAR = 365 * 24 * 3600


class NotFound(Exception):
    pass


class IsExample(Exception):
    pass


async def current_session(
    response: Response, sid: str | None = Cookie(default=None), db: AsyncSession = Depends(get_db)
) -> Session:
    """The anonymous visitor, created on their first request."""
    if sid and (session := await db.get(Session, sid)):
        return session
    session = Session()
    db.add(session)
    await db.commit()
    response.set_cookie(
        COOKIE, session.id, max_age=ONE_YEAR, httponly=True, samesite="lax", secure=get_settings().cookie_secure
    )
    return session


async def owned_project(db: AsyncSession, session: Session, project_id: str) -> Project:
    """Returns the visitor's own project or an example. Anything else looks like it does not exist."""
    project = await db.get(Project, project_id)
    if project is None or not (project.is_example or project.session_id == session.id):
        raise NotFound
    return project


async def editable_project(db: AsyncSession, session: Session, project_id: str) -> Project:
    """Like `owned_project`, but refuses examples, which have to be copied first."""
    project = await owned_project(db, session, project_id)
    if project.is_example:
        raise IsExample
    return project
