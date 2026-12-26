"""Structured JSON logging with secret redaction (PLAN.md §23.1).

Tokens, passwords, PAN, signed URLs and keys never reach the logs: sensitive field names are
masked and sensitive patterns are masked inside free text.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Mapping
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

REDACTED = "[REDACTED]"

# Matched against the key in snake_case (camelCase keys are converted first).
# Whole-word names are matched per snake_case segment, so "passed" or "token_count" stay.
SENSITIVE_KEY = re.compile(
    r"secret|credential|signature|authorization|cookie|"
    r"(^|_)(pass|passwd|password|passphrase|pwd)(_|$)|"
    r"(^|_)(tokens?|access_token|refresh_token|id_token)(_|$)|"
    r"(^|_)(api|private|encryption|signing|access)_?keys?(_|$)|"
    r"(^|_)(sig|totp|mfa_code|dsn|pan|otp|pin|aadhaar)(_|$)|"
    r"(^|_)recovery_(code|key|token|hash)e?s?(_|$)",
    re.IGNORECASE,
)
# camelCase and acronyms to snake_case: holderPan -> holder_pan, PANNumber -> pan_number.
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def is_sensitive_key(key: str) -> bool:
    snake = _CAMEL_BOUNDARY.sub("_", key).replace("-", "_").lower()
    return SENSITIVE_KEY.search(snake) is not None


TEXT_RULES: list[tuple[re.Pattern[str], str]] = [
    # Bearer and JWT-shaped tokens.
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), f"Bearer {REDACTED}"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"), REDACTED),
    # Supabase secret keys.
    (re.compile(r"\bsb_secret_[A-Za-z0-9_-]+"), REDACTED),
    # Passwords inside connection strings: scheme://user:password@host
    (re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://[^:/\s@]+:)[^@\s/]+@"), rf"\1{REDACTED}@"),
    # Indian PAN (AAAAA9999A) in any letter case, whatever its 4th (holder type) letter.
    (re.compile(r"(?i)\b[A-Z]{5}[0-9]{4}[A-Z]\b"), REDACTED),
    # Secrets in query strings, e.g. signed URLs.
    (
        re.compile(r"(?i)([?&](?:sig|signature|token|key|sv|se|sp|expires)=)[^&\s\"']+"),
        rf"\1{REDACTED}",
    ),
    # key=value or key: value pairs with sensitive names.
    (
        re.compile(r"(?i)\b(password|secret|token|api[_-]?key)(\s*[=:]\s*)[^\s,;\"'&]+"),
        rf"\1\2{REDACTED}",
    ),
]


def redact_text(text: str) -> str:
    for pattern, replacement in TEXT_RULES:
        text = pattern.sub(replacement, text)
    return text


def redact(value: Any, key: str | None = None) -> Any:
    if key is not None and is_sensitive_key(key):
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return value


# Attributes every LogRecord has; anything else was passed through `extra=`.
_STANDARD_ATTRS = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
        }
        request_id = request_id_var.get()
        if request_id:
            payload["request_id"] = request_id
        for name, value in record.__dict__.items():
            if name not in _STANDARD_ATTRS and not name.startswith("_"):
                payload[name] = redact(value, name)
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    # Uvicorn's own access log would print query strings; the request middleware logs instead.
    logging.getLogger("uvicorn.access").disabled = True
