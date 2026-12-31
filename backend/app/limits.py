import hashlib
import ipaddress
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.agents.llm import Usage
from app.config import get_settings
from app.models import ACTIVE, Run, RunKind, RunStatus

LOCK = 1  # Any fixed number. It names the database lock that `lock_limits` takes.
COUNTED = (RunKind.generate, RunKind.edit, RunKind.break_, RunKind.retry)


class LimitReached(Exception):
    pass


def _now() -> datetime:
    return datetime.now(ZoneInfo("Asia/Shanghai"))


def _today():
    return Run.created_at >= _now().replace(hour=0, minute=0, second=0, microsecond=0)


async def _count(db: AsyncSession, *conditions) -> int:
    return await db.scalar(select(func.count()).select_from(Run).where(_today(), *conditions))


async def lock_limits(db: AsyncSession) -> None:
    """Makes others wait until this transaction ends, so that counting and adding happen as one step."""
    await db.execute(select(func.pg_advisory_xact_lock(LOCK)))


async def check_site_cost(db: AsyncSession, in_flight: Decimal) -> None:
    """`in_flight` is what the unfinished runs have cost so far. It is not in the database yet."""
    spent = await db.scalar(select(func.coalesce(func.sum(Run.cost_cny), 0)).where(_today()))
    if spent + in_flight >= get_settings().site_cost_cny:
        raise LimitReached("今天全站的额度已用完，明天 0 点恢复")


async def _check_site(db: AsyncSession, in_flight: Decimal) -> None:
    await check_site_cost(db, in_flight)
    # A run that waits for the browser of its visitor uses nothing, and it may wait for long.
    working = Run.status.in_(ACTIVE) & (Run.status != RunStatus.verifying)
    active = await db.scalar(select(func.count()).select_from(Run).where(working))
    if active >= get_settings().max_active_runs:
        raise LimitReached("现在使用的人太多，请稍后再试")


async def remaining(db: AsyncSession, session_id: str, ip_hash: str) -> int:
    settings = get_settings()
    by_session = await _count(db, Run.session_id == session_id, Run.kind.in_(COUNTED))
    by_ip = await _count(db, Run.ip_hash == ip_hash, Run.kind.in_(COUNTED))
    return max(0, min(settings.runs_per_session - by_session, settings.runs_per_ip - by_ip))


async def _check_visitor(db: AsyncSession, session_id: str, ip_hash: str) -> None:
    if await remaining(db, session_id, ip_hash) == 0:
        raise LimitReached("今天的次数已用完，明天 0 点恢复")


async def limit_today(db: AsyncSession, session_id: str, ip_hash: str, in_flight: Decimal = Decimal(0)) -> str | None:
    """Why the visitor cannot start anything more today, so that the page can say it before they write a request."""
    try:
        await check_site_cost(db, in_flight)
        await _check_visitor(db, session_id, ip_hash)
    except LimitReached as reason:
        return str(reason)
    return None


async def check_limits(db: AsyncSession, session_id: str, ip_hash: str, in_flight: Decimal = Decimal(0)) -> None:
    await _check_site(db, in_flight)
    await _check_visitor(db, session_id, ip_hash)


async def check_auto_repair(
    db: AsyncSession, session_id: str, ip_hash: str, in_flight: Decimal = Decimal(0)
) -> None:
    await _check_site(db, in_flight)
    settings = get_settings()
    by_session = await _count(db, Run.session_id == session_id, Run.kind == RunKind.repair)
    # A session is free to create, so a forged crash report could otherwise start repairs without end.
    by_ip = await _count(db, Run.ip_hash == ip_hash, Run.kind == RunKind.repair)
    if by_session >= settings.auto_repairs_per_session or by_ip >= settings.auto_repairs_per_ip:
        raise LimitReached("今天的自动修复次数已用完，明天 0 点恢复")


async def check_copies(db: AsyncSession, ip_hash: str) -> None:
    if await _count(db, Run.ip_hash == ip_hash, Run.kind == RunKind.example) >= get_settings().copies_per_ip:
        raise LimitReached("今天复制示例的次数已用完，明天 0 点恢复")


def cost_cny(usage: Usage, model: str) -> Decimal:
    s = get_settings()
    price_in, price_out = s.prices.get(model, s.default_price)
    return (usage.input * price_in + usage.output * price_out) / 1_000_000


def client_ip(request: Request) -> str:
    host = request.client.host if request.client else ""
    proxy, forwarded = get_settings().trusted_proxy, request.headers.get("x-forwarded-for")
    if proxy and forwarded and ipaddress.ip_address(host) in ipaddress.ip_network(proxy):
        # The last entry is the one our own proxy added; earlier ones can be forged.
        return forwarded.split(",")[-1].strip()
    return host


def hash_ip(ip: str) -> str:
    return hashlib.sha256(f"{get_settings().ip_salt}:{ip}".encode()).hexdigest()
