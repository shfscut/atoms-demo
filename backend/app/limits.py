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
from app.models import Run, RunKind

COUNTED = (RunKind.generate, RunKind.edit, RunKind.break_, RunKind.retry)


class LimitReached(Exception):
    pass


def _now() -> datetime:
    return datetime.now(ZoneInfo("Asia/Shanghai"))


def _today():
    return Run.created_at >= _now().replace(hour=0, minute=0, second=0, microsecond=0)


async def _count(db: AsyncSession, *conditions) -> int:
    return await db.scalar(select(func.count()).select_from(Run).where(_today(), *conditions))


async def _check_site_cost(db: AsyncSession) -> None:
    spent = await db.scalar(select(func.coalesce(func.sum(Run.cost_cny), 0)).where(_today()))
    if spent >= get_settings().site_cost_cny:
        raise LimitReached("今天全站的额度已用完，明天 0 点恢复")


async def remaining(db: AsyncSession, session_id: str) -> int:
    used = await _count(db, Run.session_id == session_id, Run.kind.in_(COUNTED))
    return max(0, get_settings().runs_per_session - used)


async def check_limits(db: AsyncSession, session_id: str, ip_hash: str) -> None:
    await _check_site_cost(db)
    by_ip = await _count(db, Run.ip_hash == ip_hash, Run.kind.in_(COUNTED))
    if by_ip >= get_settings().runs_per_ip or await remaining(db, session_id) == 0:
        raise LimitReached("今天的次数已用完，明天 0 点恢复")


async def check_auto_repair(db: AsyncSession, session_id: str, ip_hash: str) -> None:
    await _check_site_cost(db)
    if await _count(db, Run.session_id == session_id, Run.kind == RunKind.repair) >= get_settings().auto_repairs_per_session:
        raise LimitReached("今天的自动修复次数已用完，明天 0 点恢复")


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
