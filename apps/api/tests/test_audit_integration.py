"""Audit writer and chain verifier against a real PostgreSQL database (ib_test)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.cli import _verify_audit
from app.db.session import session_factory
from app.models.audit import AuditLog
from app.services.audit import (
    AuditError,
    AuditEvent,
    ChainReport,
    verify_chain,
    write_audit,
    write_audits,
)
from tests.db_support import APP_URL, OWNER_URL, rebuild_schema, requires_db

pytestmark = requires_db


@pytest.fixture(scope="module", autouse=True)
def fresh_schema() -> Iterator[None]:
    rebuild_schema()
    yield


@pytest.fixture
async def app_engine() -> AsyncIterator[AsyncEngine]:
    assert APP_URL
    # 8 connections: under the dev pooler's limit, and 20 writers still have to queue.
    engine = create_async_engine(APP_URL, pool_size=8, max_overflow=0)
    yield engine
    await engine.dispose()


async def _write(engine: AsyncEngine, event: AuditEvent) -> int:
    async with session_factory(engine)() as session, session.begin():
        return (await write_audit(session, event)).id


async def _verify(engine: AsyncEngine) -> ChainReport:
    async with session_factory(engine)() as session:
        return await verify_chain(session, batch_size=7)


def _event(n: int = 0, **overrides: object) -> AuditEvent:
    values: dict[str, object] = {
        "event_type": "UPDATE",
        "entity_type": "client",
        "entity_id": uuid.uuid4(),
        "user_id": uuid.uuid4(),
        "before_state": {"name": f"Client {n}"},
        "after_state": {"name": f"Client {n} Ltd"},
        "ip_address": "192.0.2.10",
        "user_agent": "pytest",
        "request_id": f"req-{n:08d}",
    }
    values.update(overrides)
    return AuditEvent(**values)  # type: ignore[arg-type]


async def test_first_rows_form_a_chain(app_engine: AsyncEngine) -> None:
    ids = [await _write(app_engine, _event(n)) for n in range(3)]
    async with session_factory(app_engine)() as session:
        rows = (
            await session.execute(
                select(AuditLog.id, AuditLog.prev_hash, AuditLog.row_hash).order_by(AuditLog.id)
            )
        ).all()
    assert [r.id for r in rows] == ids
    assert rows[0].prev_hash is None
    assert rows[1].prev_hash == rows[0].row_hash
    assert rows[2].prev_hash == rows[1].row_hash
    assert all(len(r.row_hash) == 32 for r in rows)
    report = await _verify(app_engine)
    assert report.ok and report.rows_checked == 3


async def test_awkward_values_hash_the_same_after_storage(app_engine: AsyncEngine) -> None:
    await _write(
        app_engine,
        _event(
            before_state={
                "amount": Decimal("12345678901234.5678"),
                "units": 10.0,
                "big": 1e20,
                "tiny": 1e-7,
                "ratio": 0.1,
                "unicode": "Réconciliation ₹ 日本",
                "nested": {"list": [1, "two", None, True, {"x": -0.5}]},
                "empty": {},
            },
            after_state=None,
            ip_address="2001:0db8::0001",
            reason="Quarter-end correction",
            client_id=uuid.uuid4(),
            batch_id=uuid.uuid4(),
            session_id=uuid.uuid4(),
        ),
    )
    report = await _verify(app_engine)
    assert report.ok, report.summary()


async def test_concurrent_writers_keep_one_unbroken_chain(app_engine: AsyncEngine) -> None:
    async with session_factory(app_engine)() as session:
        before = (await session.execute(select(func.count()).select_from(AuditLog))).scalar_one()
    await asyncio.gather(*(_write(app_engine, _event(n)) for n in range(20)))
    report = await _verify(app_engine)
    assert report.ok, report.summary()
    assert report.rows_checked == before + 20


async def test_many_events_at_once_continue_the_chain_in_order(app_engine: AsyncEngine) -> None:
    def event(n: int) -> AuditEvent:
        return AuditEvent(event_type="CREATE", entity_type=f"many-{n:03d}", after_state={"n": n})

    async def many(start: int) -> None:
        async with session_factory(app_engine)() as session:
            await write_audits(session, [event(n) for n in range(start, start + 150)])
            await write_audits(session, [])  # nothing to write
            await session.commit()

    await asyncio.gather(many(0), many(150))
    async with session_factory(app_engine)() as session:
        await write_audit(session, event(300))
        await session.commit()
        names = list(
            (
                await session.execute(
                    select(AuditLog.entity_type)
                    .where(AuditLog.entity_type.like("many-%"))
                    .order_by(AuditLog.id)
                )
            ).scalars()
        )
    in_order = [f"many-{n:03d}" for n in range(300)]
    assert names[:300] in (in_order, in_order[150:] + in_order[:150])
    assert names[300:] == ["many-300"]
    assert (await _verify(app_engine)).ok


async def test_rolled_back_transaction_leaves_no_audit_row(app_engine: AsyncEngine) -> None:
    factory = session_factory(app_engine)
    async with factory() as session:
        before = (await session.execute(select(func.count()).select_from(AuditLog))).scalar_one()
    async with factory() as session:
        await write_audit(session, _event(1))
        await session.rollback()
    async with factory() as session:
        after = (await session.execute(select(func.count()).select_from(AuditLog))).scalar_one()
    assert after == before
    assert (await _verify(app_engine)).ok


async def test_writer_rejects_unknown_event_types(app_engine: AsyncEngine) -> None:
    async with session_factory(app_engine)() as session:
        with pytest.raises(AuditError, match="Unknown audit event type"):
            await write_audit(session, _event(event_type="SOMETHING_ELSE"))


async def test_secrets_are_redacted_before_storage(app_engine: AsyncEngine) -> None:
    row_id = await _write(
        app_engine, _event(after_state={"email": "a@crest.test", "password_hash": "$2b$12$x"})
    )
    async with session_factory(app_engine)() as session:
        stored = (
            await session.execute(select(AuditLog.after_state).where(AuditLog.id == row_id))
        ).scalar_one()
    assert stored == {"email": "a@crest.test", "password_hash": "[REDACTED]"}


async def test_cli_verifies_and_records_the_result(app_engine: AsyncEngine) -> None:
    assert APP_URL
    report = await _verify_audit(APP_URL, record=True)
    assert report.ok
    async with session_factory(app_engine)() as session:
        last = (
            await session.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(1))
        ).scalar_one()
    assert last.event_type == "AUDIT_CHAIN_VERIFIED"
    assert last.after_state["ok"] is True
    assert last.after_state["rows_checked"] == report.rows_checked
    assert last.prev_hash == report.head_hash
    # The recorded event is itself part of a valid chain.
    assert (await _verify(app_engine)).ok


async def test_missing_states_are_sql_null(app_engine: AsyncEngine) -> None:
    row_id = await _write(app_engine, _event(before_state=None, after_state=None))
    async with session_factory(app_engine)() as session:
        is_null = (
            await session.execute(
                text(
                    "SELECT before_state IS NULL AND after_state IS NULL "
                    "FROM ib_audit_log WHERE id = :id"
                ),
                {"id": row_id},
            )
        ).scalar_one()
    assert is_null is True
    assert (await _verify(app_engine)).ok


async def test_snapshot_isolation_is_refused(app_engine: AsyncEngine) -> None:
    async with session_factory(app_engine)() as session:
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        with pytest.raises(AuditError, match="READ COMMITTED"):
            await write_audit(session, _event())
        await session.rollback()


# Keep this test last in the module: it breaks the chain on purpose.
async def test_tampering_by_the_table_owner_is_detected(app_engine: AsyncEngine) -> None:
    """The owner can switch the trigger off (as a superuser could); the chain still shows it."""
    assert OWNER_URL
    target = await _write(app_engine, _event(99, reason="original"))
    await _write(app_engine, _event(100))

    owner = create_async_engine(OWNER_URL, pool_size=1, max_overflow=0)
    try:
        async with session_factory(owner)() as session, session.begin():
            await session.execute(text("ALTER TABLE ib_audit_log DISABLE TRIGGER USER"))
            await session.execute(
                text("UPDATE ib_audit_log SET reason = 'edited' WHERE id = :id"), {"id": target}
            )
            await session.execute(text("ALTER TABLE ib_audit_log ENABLE TRIGGER USER"))
    finally:
        await owner.dispose()

    report = await _verify(app_engine)
    assert not report.ok
    assert report.broken_at_id == target
    assert report.problem == "row_hash does not match the row's content"
    assert APP_URL
    assert (await _verify_audit(APP_URL, record=False)).ok is False
