"""Audit hashing, normalisation and chain verification, without a database."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.logging import REDACTED
from app.services.audit import (
    EVENT_TYPES,
    AuditError,
    _state,
    canonical_json,
    compute_row_hash,
    normalize_json,
    verify_rows,
)

T0 = datetime(2026, 12, 10, 9, 30, 0, 123456, tzinfo=UTC)


def _row(n: int, **overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "event_time": T0 + timedelta(seconds=n),
        "user_id": uuid.UUID(int=n),
        "event_type": "UPDATE",
        "entity_type": "client",
        "entity_id": uuid.UUID(int=1000 + n),
        "client_id": None,
        "batch_id": None,
        "before_state": {"name": f"Client {n}"},
        "after_state": {"name": f"Client {n} Ltd", "fee_pct": 1.25},
        "reason": None,
        "ip_address": "10.0.0.1",
        "user_agent": "test-agent",
        "request_id": f"req-{n:08d}",
        "session_id": None,
    }
    row.update(overrides)
    return row


def _chain(count: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    prev: bytes | None = None
    for n in range(1, count + 1):
        row = _row(n)
        row_hash = compute_row_hash(prev, row)
        rows.append({**row, "id": n, "prev_hash": prev, "row_hash": row_hash})
        prev = row_hash
    return rows


# --- Hashing -----------------------------------------------------------------------------


def test_row_hash_is_sha256_of_prev_hash_and_canonical_json() -> None:
    row = _row(1)
    assert compute_row_hash(None, row) == hashlib.sha256(canonical_json(row)).digest()
    prev = b"\x01" * 32
    assert compute_row_hash(prev, row) == hashlib.sha256(prev + canonical_json(row)).digest()


def test_canonical_json_is_sorted_compact_utf8_and_versioned() -> None:
    raw = canonical_json(_row(1, reason="Réconciliation ₹"))
    data = json.loads(raw)
    assert list(data) == sorted(data)
    assert b", " not in raw and b": " not in raw
    assert "Réconciliation ₹".encode() in raw
    assert data["v"] == 1
    assert data["event_time"] == "2026-12-10T09:30:01.123456+00:00"


def test_canonical_form_ignores_representation_differences() -> None:
    a = _row(1)
    b = _row(
        1,
        event_time=(T0 + timedelta(seconds=1)).astimezone(timezone(timedelta(hours=5, minutes=30))),
        user_id=str(uuid.UUID(int=1)).upper(),
        ip_address="10.0.0.1/32",
        before_state={"name": "Client 1"},
        after_state={"fee_pct": 1.25, "name": "Client 1 Ltd"},
    )
    assert canonical_json(a) == canonical_json(b)


def test_every_hashed_field_changes_the_hash() -> None:
    base = _row(1)
    changes = {
        "event_time": T0,
        "user_id": uuid.UUID(int=99),
        "event_type": "CREATE",
        "entity_type": "account",
        "entity_id": None,
        "client_id": uuid.UUID(int=5),
        "batch_id": uuid.UUID(int=6),
        "before_state": None,
        "after_state": {"name": "Other"},
        "reason": "typo fix",
        "ip_address": "10.0.0.2",
        "user_agent": "other",
        "request_id": "req-other",
        "session_id": uuid.UUID(int=7),
    }
    original = compute_row_hash(None, base)
    for key, value in changes.items():
        assert compute_row_hash(None, {**base, key: value}) != original, key


def test_ipv6_addresses_are_compressed() -> None:
    row = _row(1, ip_address="2001:0db8:0000:0000:0000:0000:0000:0001")
    assert json.loads(canonical_json(row))["ip_address"] == "2001:db8::1"
    with pytest.raises(AuditError, match="single hosts"):
        canonical_json(_row(1, ip_address="10.0.0.0/24"))


# --- Normalisation -----------------------------------------------------------------------


def test_normalize_json_converts_python_values() -> None:
    value = {
        "amount": Decimal("1234.50"),
        "units": 10.0,
        "ratio": 0.125,
        "on": date(2026, 3, 31),
        "at": T0,
        "id": uuid.UUID(int=3),
        "tags": ("a", "b"),
    }
    assert normalize_json(value) == {
        "amount": "1234.50",
        "units": 10,
        "ratio": 0.125,
        "on": "2026-03-31",
        "at": "2026-12-10T09:30:00.123456+00:00",
        "id": str(uuid.UUID(int=3)),
        "tags": ["a", "b"],
    }


@pytest.mark.parametrize(
    "bad",
    [float("nan"), float("inf"), Decimal("NaN"), "a\x00b", {"k\x00": 1}, {1, 2}, b"bytes"],
)
def test_normalize_json_rejects_values_postgres_would_change_or_refuse(bad: Any) -> None:
    with pytest.raises(AuditError):
        normalize_json({"v": bad})


def test_naive_timestamps_are_rejected() -> None:
    with pytest.raises(AuditError, match="timezone-aware"):
        canonical_json(_row(1, event_time=datetime(2026, 1, 1)))


json_values = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(min_value=-(2**63), max_value=2**63)
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(alphabet=st.characters(blacklist_characters="\x00", codec="utf-8")),
    lambda children: (
        st.lists(children, max_size=4)
        | st.dictionaries(
            st.text(alphabet=st.characters(blacklist_characters="\x00", codec="utf-8"), max_size=8),
            children,
            max_size=4,
        )
    ),
    max_leaves=12,
)


@given(json_values)
def test_normalized_json_is_stable_through_a_json_round_trip(value: Any) -> None:
    once = normalize_json(value)
    assert normalize_json(once) == once
    # A JSON text round trip (as JSONB storage does) must not change the canonical form.
    assert normalize_json(json.loads(json.dumps(once))) == once


def test_large_integral_floats_hash_like_the_integer_postgres_returns() -> None:
    # JSONB stores 1e20 as 100000000000000000000 and returns an int.
    assert normalize_json(1e20) == 100000000000000000000
    assert normalize_json(1.0) == 1


def test_states_never_carry_secrets() -> None:
    state = _state(
        {
            "email": "a@crest.test",
            "password_hash": "$2b$12$abc",
            "mfa_secret_encrypted": "x",
            "nested": {"refresh_token_hash": "y", "pan": "ABCPE1234F"},
            "note": "PAN ABCPE1234F given",
        }
    )
    assert state["email"] == "a@crest.test"
    assert state["password_hash"] == REDACTED
    assert state["mfa_secret_encrypted"] == REDACTED
    assert state["nested"] == {"refresh_token_hash": REDACTED, "pan": REDACTED}
    assert "ABCPE1234F" not in json.dumps(state)


def test_event_types_cover_the_plan_list() -> None:
    assert len(EVENT_TYPES) == 48  # the plan list (46), INSTRUMENT_SEED_LOAD, UPLOAD_NEW_CLIENT
    assert {"LOGIN", "PAN_REVEAL", "UPLOAD_COMMITTED", "AUDIT_CHAIN_VERIFIED"} <= EVENT_TYPES


# --- Verifier ----------------------------------------------------------------------------


def test_intact_chain_verifies() -> None:
    rows = _chain(5)
    report = verify_rows(rows)
    assert report.ok
    assert report.rows_checked == 5
    assert report.head_id == 5
    assert report.head_hash == rows[-1]["row_hash"]


def test_empty_chain_verifies() -> None:
    report = verify_rows([])
    assert report.ok and report.rows_checked == 0 and report.head_hash is None


def test_edited_content_is_detected_at_that_row() -> None:
    rows = _chain(5)
    rows[2]["after_state"] = {"name": "Changed later"}
    report = verify_rows(rows)
    assert not report.ok
    assert report.broken_at_id == 3
    assert report.problem == "row_hash does not match the row's content"
    assert report.rows_checked == 2


def test_rehashed_edit_breaks_the_next_link() -> None:
    rows = _chain(5)
    rows[2]["reason"] = "rewritten"
    rows[2]["row_hash"] = compute_row_hash(rows[2]["prev_hash"], rows[2])
    report = verify_rows(rows)
    assert (report.ok, report.broken_at_id) == (False, 4)
    assert report.problem == "prev_hash does not match the previous row"


def test_deleted_row_is_detected() -> None:
    rows = _chain(5)
    del rows[1]
    report = verify_rows(rows)
    assert (report.ok, report.broken_at_id) == (False, 3)


def test_deleted_first_row_is_detected() -> None:
    report = verify_rows(_chain(3)[1:])
    assert (report.ok, report.broken_at_id) == (False, 2)


def test_reordered_rows_are_detected() -> None:
    rows = _chain(4)
    rows[1], rows[2] = rows[2], rows[1]
    report = verify_rows(rows)
    assert not report.ok and report.broken_at_id == 3


def test_summary_is_json_friendly() -> None:
    summary = verify_rows(_chain(2)).summary()
    json.dumps(summary)
    assert summary["ok"] is True
    assert len(summary["head_hash"]) == 64


# --- Review findings ---------------------------------------------------------------------


def test_secrets_in_any_mapping_type_are_redacted() -> None:
    from collections import UserDict
    from types import MappingProxyType

    state = _state(
        {
            "a": MappingProxyType({"password": "hunter2"}),
            "b": UserDict({"api_key": "k-123"}),
        }
    )
    assert state == {"a": {"password": REDACTED}, "b": {"api_key": REDACTED}}


@pytest.mark.parametrize(
    "key",
    ["holder_pan", "company_pan", "encrypted_pan", "panNumber", "otp", "pin", "credentials",
     "encryption_key", "signingKey", "pan_last_four"],
)  # fmt: skip
def test_more_secret_key_names_are_redacted(key: str) -> None:
    assert _state({key: "value"}) == {key: REDACTED}


@pytest.mark.parametrize("key", ["panel", "time_span", "pincode", "company", "spin_rate"])
def test_ordinary_key_names_are_kept(key: str) -> None:
    assert _state({key: "value"}) == {key: "value"}


def test_lower_case_pan_in_text_is_redacted() -> None:
    assert _state({"note": "pan abcpe1234f on file"}) == {"note": f"pan {REDACTED} on file"}


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"ip_address": "1.2.3.4:5678"}, "IP address is not valid"),
        ({"request_id": uuid.UUID(int=1)}, "must be strings"),
        ({"user_agent": "bad \ud800 surrogate"}, "valid Unicode"),
    ],
)
def test_bad_input_raises_audit_error(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(AuditError, match=message):
        canonical_json(_row(1, **overrides))


def test_verify_audit_exits_3_when_the_database_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli
    from app.core.config import Settings

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        environment="test",
        database_url="postgresql+asyncpg://ib_app:x@127.0.0.1:1/postgres",
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    assert cli.main(["verify-audit"]) == cli.EXIT_COULD_NOT_RUN
    captured = capsys.readouterr()
    assert "could not run" in captured.err
    assert "127.0.0.1" not in captured.err and "x@" not in captured.err


def test_cli_reports_invalid_settings_without_values(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli
    from app.core.config import Settings

    def broken_settings() -> Settings:
        # Production settings missing their database URL, holding a fake secret.
        return Settings(
            _env_file=None,  # type: ignore[call-arg]
            environment="prod",
            owner_password="FakeSecretValue123",
        )

    monkeypatch.setattr(cli, "get_settings", broken_settings)
    for command in (["verify-audit"], ["bootstrap-db"]):
        assert cli.main(command) == cli.EXIT_SETTINGS
        err = capsys.readouterr().err
        assert "Settings are not valid" in err
        assert "FakeSecretValue123" not in err
