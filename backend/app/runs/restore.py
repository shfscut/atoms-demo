from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ACTIVE, Message, Project, Run, Version, VersionSource, VersionStatus, add_version
from app.runs.manager import ProjectBusy


class CannotRestore(Exception):
    pass


async def restore_version(db: AsyncSession, old: Version) -> Version:
    """Copies an earlier version to a new current one. Nothing is deleted and no model is called."""
    if old.status != VersionStatus.ok or old.source == VersionSource.break_:
        raise CannotRestore
    # The lock also makes a run that is just starting wait, because its foreign key needs this row.
    project = await db.scalar(select(Project).where(Project.id == old.project_id).with_for_update())
    if await db.scalar(select(Run.id).where(Run.project_id == project.id, Run.status.in_(ACTIVE))):
        raise ProjectBusy
    version = await add_version(
        db,
        project.id,
        VersionSource.restore,
        status=VersionStatus.ok,
        base_version_id=old.id,
        files=old.files,
        js=old.js,
        css=old.css,
    )
    project.current_version_id = version.id
    # The agents read the conversation. Without this they would believe that later changes are still there.
    note = f"用户恢复了版本 {old.number}，在它之后做的修改都不在现在的代码里。"
    db.add(Message(project_id=project.id, role="system", content=note))
    await db.commit()
    return version
