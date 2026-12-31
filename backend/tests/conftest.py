import os

ADMIN_URL = "postgresql://atoms:atoms@127.0.0.1:5433/atoms"
# Two processes can share the tests if each has a database of its own: TEST_DATABASE=atoms_test_2 uv run pytest …
TEST_DATABASE = os.environ.get("TEST_DATABASE", "atoms_test")
os.environ["DATABASE_URL"] = f"postgresql+asyncpg://atoms:atoms@127.0.0.1:5433/{TEST_DATABASE}"
os.environ["IP_SALT"] = "test"
os.environ |= {"RUNS_PER_SESSION": "10", "RUNS_PER_IP": "30", "AUTO_REPAIRS_PER_SESSION": "20", "SITE_COST_CNY": "20"}

import asyncpg  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import db as database  # noqa: E402
from app.models import Base, Project, Session  # noqa: E402


@pytest_asyncio.fixture(scope="session")
async def schema():
    admin = await asyncpg.connect(ADMIN_URL)
    await admin.execute(f"DROP DATABASE IF EXISTS {TEST_DATABASE} WITH (FORCE)")
    await admin.execute(f"CREATE DATABASE {TEST_DATABASE}")
    await admin.close()
    await database.create_tables()
    yield
    await database.engine().dispose()


@pytest_asyncio.fixture
async def db(schema):
    async with database.engine().begin() as connection:
        names = ", ".join(t.name for t in Base.metadata.sorted_tables)
        await connection.execute(text(f"TRUNCATE {names} CASCADE"))
    async with database.session_factory()() as session:
        yield session


@pytest_asyncio.fixture
async def owner(db):
    session = Session()
    db.add(session)
    await db.commit()
    return session


@pytest_asyncio.fixture
async def project(db, owner):
    project = Project(session_id=owner.id, title="测试")
    db.add(project)
    await db.commit()
    return project


@pytest.fixture
def settings():
    from app.config import get_settings

    value = get_settings()
    before = value.model_dump()
    yield value
    for name, old in before.items():
        setattr(value, name, old)
