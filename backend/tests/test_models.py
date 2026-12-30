import pytest
from sqlalchemy.exc import IntegrityError

from app.models import ErrorInfo, Run, RunKind, RunStatus, Version, VersionSource, add_version


def run_of(project, status=RunStatus.queued):
    return Run(project_id=project.id, session_id=project.session_id, kind=RunKind.generate, status=status, ip_hash="h")


async def test_one_active_run_per_project(db, project):
    first = run_of(project)
    db.add(first)
    await db.commit()

    for status in (RunStatus.queued, RunStatus.verifying):
        db.add(run_of(project, status))
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()
        await db.refresh(project)

    await db.refresh(first)
    first.status = RunStatus.stopped
    await db.commit()
    db.add(run_of(project))
    await db.commit()


async def test_version_numbers_increment(db, project):
    for expected in (1, 2, 3):
        version = await add_version(db, project.id, VersionSource.edit, files={"/src/App.tsx": "x"}, js="j", css="c")
        assert version.number == expected
    await db.commit()
    db.add(Version(project_id=project.id, number=3, source=VersionSource.edit, files={}, js="", css=""))
    with pytest.raises(IntegrityError):
        await db.commit()


def test_error_info_is_truncated():
    error = ErrorInfo(kind="runtime", name="n" * 200, message="m" * 2000, stack="s" * 5000)
    assert (len(error.name), len(error.message), len(error.stack)) == (100, 1000, 3000)
