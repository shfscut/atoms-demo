from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from starlette.requests import Request

from app import limits
from app.agents.llm import Usage
from app.limits import LimitReached, check_auto_repair, check_limits, client_ip, cost_cny, hash_ip, limit_today, remaining
from app.models import Project, Run, RunKind, RunStatus, Session


async def add_runs(db, count, *, session=None, kind=RunKind.edit, ip="ip", cost=0, at=None):
    if session is None:
        session = Session()
        db.add(session)
        await db.flush()
    project = Project(session_id=session.id, title="p")
    db.add(project)
    await db.flush()
    for _ in range(count):
        run = Run(
            project_id=project.id, session_id=session.id, kind=kind, status=RunStatus.succeeded, ip_hash=ip, cost_cny=cost
        )
        if at:
            run.created_at = at
        db.add(run)
    await db.commit()


async def test_session_limit(db, owner):
    await add_runs(db, 9, session=owner)
    await add_runs(db, 5, session=owner, kind=RunKind.repair)
    assert await remaining(db, owner.id, "other") == 1
    await check_limits(db, owner.id, "other")
    await add_runs(db, 1, session=owner, kind=RunKind.break_)
    assert await remaining(db, owner.id, "other") == 0
    with pytest.raises(LimitReached, match="今天的次数已用完，明天 0 点恢复"):
        await check_limits(db, owner.id, "other")


async def test_day_starts_at_midnight_in_shanghai(db, owner, monkeypatch):
    now = datetime.fromisoformat("2026-01-02T00:30:00+08:00")
    monkeypatch.setattr(limits, "_now", lambda: now)
    await add_runs(db, 10, session=owner, at=now - timedelta(minutes=31))
    assert await remaining(db, owner.id, "other") == 10
    await add_runs(db, 1, session=owner, at=now - timedelta(minutes=29))
    assert await remaining(db, owner.id, "other") == 9


async def test_ip_limit(db, owner):
    await add_runs(db, 29)
    await check_limits(db, owner.id, "ip")
    await add_runs(db, 1)
    with pytest.raises(LimitReached):
        await check_limits(db, owner.id, "ip")
    await check_limits(db, owner.id, "another")


async def test_global_cost_limit(db, owner):
    await add_runs(db, 1, kind=RunKind.repair, cost=Decimal("19.99"))
    await check_limits(db, owner.id, "x")
    await add_runs(db, 1, kind=RunKind.repair, cost=Decimal("0.01"))
    for check in (check_limits, check_auto_repair):
        with pytest.raises(LimitReached, match="全站"):
            await check(db, owner.id, "x")


async def test_auto_repair_limit(db, owner):
    await add_runs(db, 19, session=owner, kind=RunKind.repair)
    await check_auto_repair(db, owner.id, "x")
    await add_runs(db, 1, session=owner, kind=RunKind.repair)
    with pytest.raises(LimitReached, match="自动修复"):
        await check_auto_repair(db, owner.id, "x")
    await check_limits(db, owner.id, "x")


def test_cost(settings):
    settings.prices = {"m": (Decimal(2), Decimal(8))}
    assert cost_cny(Usage(1_000_000, 500_000, 0), "m") == Decimal(6)
    assert cost_cny(Usage(1_000_000, 0, 0), "unknown") == settings.default_price[0]


def request_from(host, forwarded=None):
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "client": (host, 1), "headers": headers})


def test_forwarded_ip_only_from_trusted_proxy(settings):
    settings.trusted_proxy = "172.16.0.0/12"
    assert client_ip(request_from("172.20.0.3", "9.9.9.9, 1.2.3.4")) == "1.2.3.4"
    assert client_ip(request_from("8.8.8.8", "1.2.3.4")) == "8.8.8.8"
    settings.trusted_proxy = ""
    assert client_ip(request_from("172.20.0.3", "1.2.3.4")) == "172.20.0.3"


def test_ip_is_hashed():
    assert "1.2.3.4" not in hash_ip("1.2.3.4")
    assert hash_ip("1.2.3.4") == hash_ip("1.2.3.4") != hash_ip("1.2.3.5")


async def test_auto_repairs_are_also_limited_by_ip(db, owner, settings):
    settings.auto_repairs_per_ip = 5
    await add_runs(db, 5, kind=RunKind.repair)
    with pytest.raises(LimitReached, match="自动修复"):
        await check_auto_repair(db, owner.id, "ip")
    await check_auto_repair(db, owner.id, "another")


async def test_cost_of_running_work_counts(db, owner):
    for check in (check_limits, check_auto_repair):
        await check(db, owner.id, "x", in_flight=Decimal("19.99"))
        with pytest.raises(LimitReached, match="全站"):
            await check(db, owner.id, "x", in_flight=Decimal(20))


async def test_too_many_runs_at_once(db, owner, settings):
    settings.max_active_runs = 2
    for _ in range(2):
        project = Project(session_id=owner.id, title="p")
        db.add(project)
        await db.flush()
        db.add(Run(project_id=project.id, session_id=owner.id, kind=RunKind.repair, ip_hash="ip"))
    await db.commit()
    for check in (check_limits, check_auto_repair):
        with pytest.raises(LimitReached, match="稍后再试"):
            await check(db, owner.id, "x")


async def test_runs_that_wait_for_a_browser_leave_room_for_others(db, project, owner, settings):
    settings.max_active_runs = 1
    db.add(Run(project_id=project.id, session_id=owner.id, kind=RunKind.repair, ip_hash="ip", status=RunStatus.verifying))
    await db.commit()
    for check in (check_limits, check_auto_repair):
        await check(db, owner.id, "x")


def test_list_price_of_the_model_in_use():
    assert cost_cny(Usage(1_000_000, 1_000_000, 0), "kimi-k3.1-pro") == Decimal(81)


async def test_the_page_is_told_why_nothing_can_start(db, owner, settings):
    assert await limit_today(db, owner.id, "ip") is None
    await add_runs(db, 30)
    assert await remaining(db, owner.id, "ip") == 0
    assert await limit_today(db, owner.id, "ip") == "今天的次数已用完，明天 0 点恢复"
    assert await limit_today(db, owner.id, "another") is None
    settings.site_cost_cny = Decimal(1)
    assert await limit_today(db, owner.id, "another", Decimal(1)) == "今天全站的额度已用完，明天 0 点恢复"
    assert await remaining(db, owner.id, "another") == 10  # Theirs is not used up, so the number alone would mislead.
