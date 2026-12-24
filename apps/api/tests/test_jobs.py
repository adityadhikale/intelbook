"""The job queue and worker (PLAN.md §20.5) against a real database."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.errors import AppError
from app.db.bootstrap import connect, params_from_url
from app.db.session import session_factory
from app.services import jobs
from app.worker.runner import Handler, run_forever, run_one
from tests.db_support import APP_URL, OWNER_URL, rebuild_schema, requires_db

pytestmark = requires_db

Factory = async_sessionmaker[AsyncSession]


@pytest.fixture(scope="module", autouse=True)
def fresh_schema() -> Iterator[None]:
    rebuild_schema()
    yield


@pytest.fixture
async def owner() -> AsyncIterator[asyncpg.Connection]:
    assert OWNER_URL
    conn = await connect(params_from_url(OWNER_URL))
    await conn.execute("DELETE FROM ib_jobs")  # each test starts with an empty queue
    yield conn
    await conn.close()


@pytest.fixture
async def factory() -> AsyncIterator[Factory]:
    assert APP_URL
    engine = create_async_engine(APP_URL, pool_size=6, max_overflow=0)
    yield session_factory(engine)
    await engine.dispose()


async def _row(owner: asyncpg.Connection, job_id: uuid.UUID) -> asyncpg.Record:
    row = await owner.fetchrow("SELECT * FROM ib_jobs WHERE id = $1", job_id)
    assert row is not None
    return row


async def _enqueue(factory: Factory, job_type: str = "send_email", **kw: Any) -> uuid.UUID:
    async with factory() as db:
        return await jobs.enqueue(db, job_type, {"to": "someone"}, **kw)


async def _due_now(owner: asyncpg.Connection, job_id: uuid.UUID) -> None:
    await owner.execute("UPDATE ib_jobs SET run_after = now() WHERE id = $1", job_id)


async def test_a_job_runs_once_and_is_done(factory: Factory, owner: asyncpg.Connection) -> None:
    seen: list[dict[str, Any]] = []

    async def handler(_: Factory, payload: dict[str, Any]) -> None:
        seen.append(payload)

    job_id = await _enqueue(factory)
    assert await run_one(factory, {"send_email": handler}, "w1") is True
    assert await run_one(factory, {"send_email": handler}, "w1") is False  # queue is empty
    assert seen == [{"to": "someone"}]
    row = await _row(owner, job_id)
    assert row["status"] == "done" and row["attempts"] == 1 and row["finished_at"] is not None
    assert row["locked_by"] is None and row["last_error"] is None


async def test_unknown_job_types_are_refused(factory: Factory) -> None:
    with pytest.raises(AppError):
        await _enqueue(factory, "mine_bitcoin")


async def test_a_delayed_job_waits_until_it_is_due(
    factory: Factory, owner: asyncpg.Connection
) -> None:
    async def handler(_: Factory, __: dict[str, Any]) -> None: ...

    job_id = await _enqueue(factory, delay=timedelta(hours=1))
    assert await run_one(factory, {"send_email": handler}, "w1") is False
    await _due_now(owner, job_id)
    assert await run_one(factory, {"send_email": handler}, "w1") is True


async def test_a_failing_job_is_retried_with_backoff_then_fails(
    factory: Factory, owner: asyncpg.Connection
) -> None:
    async def handler(_: Factory, __: dict[str, Any]) -> None:
        raise RuntimeError("PAN ABCPE1234F could not be read, password=hunter2-secret")

    handlers: dict[str, Handler] = {"send_email": handler}
    job_id = await _enqueue(factory)
    for attempt in (1, 2):
        assert await run_one(factory, handlers, "w1") is True
        row = await _row(owner, job_id)
        assert row["status"] == "queued" and row["attempts"] == attempt
        wait = await owner.fetchval("SELECT run_after - now() FROM ib_jobs WHERE id = $1", job_id)
        assert wait > timedelta(seconds=30)  # backed off: not due yet
        assert await run_one(factory, handlers, "w1") is False
        await _due_now(owner, job_id)
    assert await run_one(factory, handlers, "w1") is True
    row = await _row(owner, job_id)
    assert row["status"] == "failed" and row["attempts"] == 3 and row["finished_at"] is not None
    assert row["last_error"].startswith("RuntimeError:")
    assert "ABCPE1234F" not in row["last_error"] and "hunter2-secret" not in row["last_error"]
    assert await run_one(factory, handlers, "w1") is False  # a failed job is not run again


async def test_a_job_without_a_handler_fails_at_once(
    factory: Factory, owner: asyncpg.Connection
) -> None:
    job_id = await _enqueue(factory, "generate_report")
    assert await run_one(factory, {}, "w1") is True
    row = await _row(owner, job_id)
    assert row["status"] == "failed" and row["attempts"] == 1
    assert row["last_error"] == "No handler for this job type."


async def test_two_workers_never_take_the_same_job(factory: Factory) -> None:
    for _ in range(6):
        await _enqueue(factory)

    async def take(name: str) -> list[uuid.UUID]:
        taken: list[uuid.UUID] = []
        while True:
            async with factory() as db:
                claimed = await jobs.claim_next(db, name)
            if claimed is None:
                return taken
            taken.append(claimed.id)

    a, b, c = await asyncio.gather(take("w1"), take("w2"), take("w3"))
    everything = a + b + c
    assert len(everything) == 6 and len(set(everything)) == 6


async def test_jobs_run_oldest_first(factory: Factory) -> None:
    first = await _enqueue(factory)
    second = await _enqueue(factory)
    async with factory() as db:
        one = await jobs.claim_next(db, "w1")
        two = await jobs.claim_next(db, "w1")
    assert one is not None and two is not None
    assert (one.id, two.id) == (first, second)


async def test_jobs_of_a_dead_worker_are_put_back(
    factory: Factory, owner: asyncpg.Connection
) -> None:
    first = await _enqueue(factory)
    last = await _enqueue(factory)
    fresh = await _enqueue(factory)
    async with factory() as db:
        for _ in range(3):
            assert await jobs.claim_next(db, "dead-worker") is not None
    await owner.execute(
        "UPDATE ib_jobs SET locked_at = now() - interval '1 hour' WHERE id = ANY($1)",
        [first, last],
    )
    await owner.execute("UPDATE ib_jobs SET attempts = 3 WHERE id = $1", last)
    async with factory() as db:
        assert await jobs.recover_stale(db) == 2
    assert (await _row(owner, first))["status"] == "queued"
    assert (await _row(owner, last))["status"] == "failed"
    assert (await _row(owner, fresh))["status"] == "running"  # its lock is recent: left alone


async def test_a_late_failure_does_not_touch_a_job_that_finished(
    factory: Factory, owner: asyncpg.Connection
) -> None:
    job_id = await _enqueue(factory)
    async with factory() as db:
        claimed = await jobs.claim_next(db, "w1")
    assert claimed is not None
    async with factory() as db:
        assert await jobs.complete(db, claimed, "w1") is True
    async with factory() as db:
        assert await jobs.fail(db, claimed, "w1", RuntimeError("late")) == "gone"
    assert (await _row(owner, job_id))["status"] == "done"


async def test_the_worker_loop_works_through_jobs_and_stops(
    factory: Factory, owner: asyncpg.Connection
) -> None:
    done: list[int] = []

    async def handler(_: Factory, payload: dict[str, Any]) -> None:
        done.append(1)

    kept_up: list[int] = []

    async def upkeep(_: Factory) -> None:
        kept_up.append(1)

    ids = [await _enqueue(factory) for _ in range(3)]
    stop = asyncio.Event()
    task = asyncio.create_task(
        run_forever(
            factory, {"send_email": handler}, stop=stop, poll_seconds=0.05, me="w1", upkeep=upkeep
        )
    )
    for _ in range(100):
        if len(done) == 3:
            break
        await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, timeout=5)
    assert len(done) == 3 and kept_up == [1]  # once at the start, then every minute
    assert [(await _row(owner, i))["status"] for i in ids] == ["done"] * 3


async def test_the_app_role_cannot_delete_jobs(factory: Factory, owner: asyncpg.Connection) -> None:
    await _enqueue(factory)
    async with factory() as db:
        with pytest.raises(Exception, match="permission denied"):
            await db.execute(text("DELETE FROM ib_jobs"))


async def test_a_worker_that_lost_its_job_cannot_finish_or_fail_it(
    factory: Factory, owner: asyncpg.Connection
) -> None:
    job_id = await _enqueue(factory)
    async with factory() as db:
        first = await jobs.claim_next(db, "slow")
    assert first is not None
    # The slow worker looked dead: the job went back and another worker took it.
    await owner.execute("UPDATE ib_jobs SET locked_at = now() - interval '1 hour'")
    async with factory() as db:
        assert await jobs.recover_stale(db) == 1
    async with factory() as db:
        second = await jobs.claim_next(db, "fast")
    assert second is not None and second.attempt == 2
    async with factory() as db:
        assert await jobs.complete(db, first, "slow") is False
    async with factory() as db:
        assert await jobs.fail(db, first, "slow", RuntimeError("late")) == "gone"
    async with factory() as db:
        assert await jobs.heartbeat(db, first, "slow") is False
    row = await _row(owner, job_id)
    assert row["status"] == "running" and row["locked_by"] == "fast" and row["attempts"] == 2
    async with factory() as db:
        assert await jobs.complete(db, second, "fast") is True


async def test_a_long_handler_keeps_its_lock_fresh(
    factory: Factory, owner: asyncpg.Connection
) -> None:
    async def slow(_: Factory, __: dict[str, Any]) -> None:
        await owner.execute("UPDATE ib_jobs SET locked_at = now() - interval '1 hour'")
        await asyncio.sleep(0.5)  # several heartbeats
        age = await owner.fetchval("SELECT now() - locked_at FROM ib_jobs")
        assert age < timedelta(minutes=1)

    job_id = await _enqueue(factory)
    assert await run_one(factory, {"send_email": slow}, "w1", heartbeat_seconds=0.1) is True
    assert (await _row(owner, job_id))["status"] == "done"


async def test_a_shutdown_mid_job_hands_it_back_without_using_an_attempt(
    factory: Factory, owner: asyncpg.Connection
) -> None:
    started = asyncio.Event()

    async def hang(_: Factory, __: dict[str, Any]) -> None:
        started.set()
        await asyncio.sleep(60)

    job_id = await _enqueue(factory)
    task = asyncio.create_task(run_one(factory, {"send_email": hang}, "w1"))
    await asyncio.wait_for(started.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    row = await _row(owner, job_id)
    assert row["status"] == "queued" and row["attempts"] == 0 and row["locked_by"] is None


async def test_a_failure_message_has_pans_blanked(
    factory: Factory, owner: asyncpg.Connection
) -> None:
    async def handler(_: Factory, __: dict[str, Any]) -> None:
        raise RuntimeError("could not save 123456789012 for ABCPE1234F")

    job_id = await _enqueue(factory)
    await run_one(factory, {"send_email": handler}, "w1")
    assert "ABCPE1234F" not in (await _row(owner, job_id))["last_error"]
