"""Log redaction and structured request logs (PLAN.md §23.1)."""

import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.core.logging import REDACTED, JsonFormatter, redact, redact_text

JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJlLXNpZ25hdHVyZQ"


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        (f"Authorization: Bearer {JWT}", JWT),
        (f"token in text {JWT} here", JWT),
        ("PAN is ABCPE1234F for holder", "ABCPE1234F"),
        ("download https://x/ib-uploads/a.xlsx?expires=1&sig=deadbeef99", "deadbeef99"),
        ("password=hunter2-secret now", "hunter2-secret"),
        ("api_key: sk_live_abcdef", "sk_live_abcdef"),
    ],
)
def test_text_redaction(raw: str, secret: str) -> None:
    cleaned = redact_text(raw)
    assert secret not in cleaned
    assert REDACTED in cleaned


def test_plain_text_is_unchanged() -> None:
    text = "Upload processed for CCL-000012: 47 holdings changed"
    assert redact_text(text) == text


def test_sensitive_keys_are_masked_recursively() -> None:
    data = {
        "email": "a@crest.test",
        "password": "x",
        "nested": {"refresh_token": "y", "pan_last_four": "1234", "items": [{"secret": "z"}]},
    }
    assert redact(data) == {
        "email": "a@crest.test",
        "password": REDACTED,
        "nested": {
            "refresh_token": REDACTED,
            "pan_last_four": REDACTED,
            "items": [{"secret": REDACTED}],
        },
    }


def test_formatter_emits_json_with_redacted_extras() -> None:
    record = logging.makeLogRecord(
        {"name": "t", "levelname": "INFO", "msg": "login for %s", "args": ("a@crest.test",)}
    )
    record.password = "hunter2"
    record.path = "/api/v1/intelbook/auth/token"
    payload = json.loads(JsonFormatter().format(record))
    assert payload["message"] == "login for a@crest.test"
    assert payload["password"] == REDACTED
    assert payload["path"] == "/api/v1/intelbook/auth/token"


def test_request_log_has_path_but_no_query(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="intelbook.request"):
        client.get("/api/v1/intelbook/health?token=abc123secret")
    records = [r for r in caplog.records if r.name == "intelbook.request"]
    assert records, "request was not logged"
    record = records[-1]
    assert record.path == "/api/v1/intelbook/health"  # type: ignore[attr-defined]
    assert record.status == 200  # type: ignore[attr-defined]
    assert "abc123secret" not in JsonFormatter().format(record)


def test_logging_redacts_any_mapping_and_more_key_names() -> None:
    from types import MappingProxyType

    data = {"m": MappingProxyType({"holderPan": "ABCPE1234F", "otp": "123456"}), "panel": "x"}
    assert redact(data) == {"m": {"holderPan": REDACTED, "otp": REDACTED}, "panel": "x"}


@pytest.mark.parametrize(
    "key",
    ["PANNumber", "OTPCode", "holderPan", "pin_code", "db_dsn", "accessKey", "aadhaar",
     "recovery_codes", "refreshToken", "Password", "user-passwd"],
)  # fmt: skip
def test_sensitive_key_variants_are_redacted(key: str) -> None:
    assert redact({key: "value"}) == {key: REDACTED}


@pytest.mark.parametrize(
    "key",
    ["passed", "tests_passed", "bypass_cache", "passenger_count", "compass",
     "recovery_rate", "cost_recovery", "panel", "spinner", "pincode", "pinned", "company",
     "path", "method", "status", "latency_ms", "request_id", "user_id", "options"],
)  # fmt: skip
def test_ordinary_key_names_are_not_redacted(key: str) -> None:
    assert redact({key: "value"}) == {key: "value"}


def test_passwords_in_connection_strings_are_redacted() -> None:
    text = "connect failed: postgresql+asyncpg://ib_app:S3cretPw@db.host:5432/postgres"
    out = redact_text(text)
    assert "S3cretPw" not in out
    assert "postgresql+asyncpg://ib_app:[REDACTED]@db.host:5432/postgres" in out


def test_pan_rule_skips_words_that_cannot_be_pans() -> None:
    assert redact_text("file sales2024.xlsx") == "file sales2024.xlsx"
    # PAN-shaped words are hidden even when they are not PANs: safer than missing one.
    assert redact_text("file sales2024q.xlsx") == f"file {REDACTED}.xlsx"
    assert redact_text("req abcde1234f done") == f"req {REDACTED} done"  # any 4th letter
    assert redact_text("pan abcpe1234f") == f"pan {REDACTED}"
