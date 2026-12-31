import asyncio

from scripts.common import Budget


async def test_waits_until_running_work_shows_what_it_cost():
    budget = Budget(limit=5)
    assert await budget.enter(2) and await budget.enter(2)
    third = asyncio.create_task(budget.enter(2))
    await asyncio.sleep(0.01)
    assert not third.done()  # 3 x 2 could be more than 5.
    await budget.leave(2, cost=0.5)
    assert await third


async def test_cheap_work_needs_less_room():
    budget = Budget(limit=5)
    assert await budget.enter(4)
    assert await asyncio.wait_for(budget.enter(1), 1)


async def test_refuses_what_could_go_over_the_limit():
    budget = Budget(limit=5)
    assert await budget.enter(2)
    await budget.leave(2, cost=3.5)
    assert not await budget.enter(2)
    assert budget.spent == 3.5
