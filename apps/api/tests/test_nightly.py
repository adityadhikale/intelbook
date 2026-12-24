# ruff: noqa: F811
"""The nightly jobs and the Admin emails (PLAN.md §9, §22.4, §22.6, §25.4). Synthetic data."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError

from app.services import nightly, notices
from app.services.email import ConsoleEmailSender
from app.worker.handlers import upkeep
from tests.test_auth_flow import Seeded, _seed
from tests.test_uploads import (  # noqa: F401  (fixtures and helpers)
    BASE,
    Tokens,
    _download,
    _new_client,
    _process,
    _send,
    client,
    factory,
    files,
    fresh_schema,
    owner,
    pytestmark,
    tokens,
    users,
)


async def _notices(owner: asyncpg.Connection, notice: str) -> list[dict[str, Any]]:
    rows = await owner.fetch(
        "SELECT payload::text AS p FROM ib_jobs WHERE job_type = 'send_email' "
        "AND payload->>'notice' = $1 ORDER BY created_at",
        notice,
    )
    return [json.loads(r["p"]) for r in rows]


async def test_each_job_is_queued_once_a_night(factory: Any, owner: asyncpg.Connection) -> None:
    await upkeep(factory)
    await upkeep(factory)
    sql = "SELECT job_type FROM ib_jobs WHERE payload ? 'night' ORDER BY job_type"
    names = [r["job_type"] for r in await owner.fetch(sql)]
    assert names == sorted(nightly.NIGHTLY_JOBS)
    await owner.execute(
        "UPDATE ib_jobs SET payload = jsonb_build_object('night', '2026-01-01') "
        "WHERE job_type = 'verify_audit'"
    )
    assert await nightly.queue_nightly(factory) == 1  # another night's job does not count


async def test_uploads_left_in_review_expire(
    client: TestClient, tokens: Tokens, factory: Any, files: Any, owner: asyncpg.Connection
) -> None:
    cid, _ = _new_client(client, tokens)
    ids = []
    for _ in range(3):
        sent = _send(client, tokens, _download(client, tokens, cid))
        assert sent.status_code == 201, sent.text
        ids.append(sent.json()["data"]["id"])
        await _process(factory, files, ids[-1])
    old, fresh, failed = ids
    age = "UPDATE ib_uploads SET uploaded_at = now() - interval '40 days', processed_at = now() - "
    await owner.execute(age + "interval '15 days' WHERE id = $1", uuid.UUID(old))
    # Sent long ago, but read again within the 14 days: somebody works on it.
    await owner.execute(age + "interval '13 days' WHERE id = $1", uuid.UUID(fresh))
    await owner.execute(
        age + "interval '15 days', status = 'failed' WHERE id = $1", uuid.UUID(failed)
    )

    assert await nightly.expire_uploads(factory) == 1
    assert await nightly.expire_uploads(factory) == 0
    rows = {
        str(r["id"]): r
        for r in await owner.fetch("SELECT * FROM ib_uploads WHERE id = ANY($1)",
                                   [uuid.UUID(i) for i in ids])
    }  # fmt: skip
    assert rows[old]["status"] == "discarded" and rows[old]["discard_reason"] == "expired"
    assert rows[old]["discarded_at"] is not None and rows[old]["discarded_by"] is None
    assert rows[fresh]["status"] == "review_required" and rows[failed]["status"] == "failed"
    seen = client.get(f"{BASE}/uploads/{old}", headers=tokens["analyst"]).json()["data"]
    assert (seen["status"], seen["expired"]) == ("discarded", True)
    event = await owner.fetchrow(
        "SELECT * FROM ib_audit_log WHERE event_type = 'UPLOAD_EXPIRED' AND entity_id = $1",
        uuid.UUID(old),
    )
    assert event is not None and event["client_id"] == uuid.UUID(cid) and event["user_id"] is None


async def test_old_sessions_go_and_only_those(factory: Any, owner: asyncpg.Connection) -> None:
    user = await _seed("viewer")
    for name, days in (("old", 31), ("recent", 29), ("live", -1)):
        await owner.execute(
            "INSERT INTO ib_sessions (user_id, refresh_token_hash, expires_at) "
            "VALUES ($1, $2, now() - $3::interval)",
            user.id, f"{user.id}-{name}", timedelta(days=days),
        )  # fmt: skip
    assert await nightly.purge_sessions(factory) == 1
    left = await owner.fetch(
        "SELECT refresh_token_hash AS h FROM ib_sessions WHERE user_id = $1", user.id
    )
    assert {r["h"].rsplit("-", 1)[1] for r in left} == {"recent", "live"}
    async with factory() as db:
        from sqlalchemy import text

        with pytest.raises(DBAPIError, match="permission denied"):
            await db.execute(text("DELETE FROM ib_sessions"))


async def test_a_pan_notice_names_the_codes_and_never_the_pan(
    client: TestClient,
    tokens: Tokens,
    users: dict[str, Seeded],
    factory: Any,
    owner: asyncpg.Connection,
) -> None:
    gone = await _seed("admin", mfa=True, active=False)
    cid, code = _new_client(client, tokens)
    body = {"holderCode": "RAO-01", "name": "Test Person", "holderType": "individual",
            "pan": "ABCPE1234F"}  # fmt: skip
    made = client.post(f"{BASE}/clients/{cid}/holders", json=body, headers=tokens["analyst"])
    hid = made.json()["data"]["id"]
    r = client.post(f"{BASE}/holders/{hid}/pan/reveal", headers=tokens["admin"])
    assert r.status_code == 200, r.text
    sent = [p for p in await _notices(owner, notices.PAN_REVEALED) if p["holder_id"] == hid]
    assert str(users["admin"].id) in {p["to"] for p in sent}
    assert str(gone.id) not in {p["to"] for p in sent}

    sender = ConsoleEmailSender("IntelBook")
    mine = next(p for p in sent if p["to"] == str(users["admin"].id))
    await notices.send_notice(factory, sender, mine)
    (mail,) = sender.sent
    assert mail.to == users["admin"].email
    assert "RAO-01" in mail.text and code in mail.text and users["admin"].email in mail.text
    assert "ABCPE1234F" not in mail.text + mail.subject and "Test Person" not in mail.text
    # An Admin deactivated before it is sent gets nothing.
    await notices.send_notice(factory, sender, {**mine, "to": str(gone.id)})
    assert len(sender.sent) == 1


async def test_the_chain_is_checked_and_a_break_tells_the_admins(
    factory: Any, users: dict[str, Seeded], owner: asyncpg.Connection
) -> None:
    """Last in this module: it damages the log on purpose."""
    checks = "SELECT count(*) FROM ib_audit_log WHERE event_type = 'AUDIT_CHAIN_VERIFIED'"
    before = await owner.fetchval(checks)
    assert await nightly.verify_audit(factory) is True
    assert await owner.fetchval(checks) == before + 1
    assert await _notices(owner, notices.AUDIT_BROKEN) == []

    target = await owner.fetchval("SELECT min(id) FROM ib_audit_log")
    async with owner.transaction():
        await owner.execute("ALTER TABLE ib_audit_log DISABLE TRIGGER USER")
        await owner.execute("UPDATE ib_audit_log SET reason = 'edited' WHERE id = $1", target)
        await owner.execute("ALTER TABLE ib_audit_log ENABLE TRIGGER USER")
    assert await nightly.verify_audit(factory) is False
    sent = await _notices(owner, notices.AUDIT_BROKEN)
    assert str(users["admin"].id) in {p["to"] for p in sent}
    sender = ConsoleEmailSender("IntelBook")
    await notices.send_notice(factory, sender, sent[0])
    assert f"First bad entry: {target}" in sender.sent[0].text
