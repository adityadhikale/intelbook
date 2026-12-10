"""Standard response envelope (PLAN.md §17.1).

Success: {"isSuccess": true, "message": "OK", "data": {...}, "meta": {...}}
Failure: {"isSuccess": false, "message": "...", "data": null,
          "errors": [{"code", "field", "detail"}]}
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi.responses import JSONResponse


def ok(data: Any = None, message: str = "OK", meta: dict[str, Any] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"isSuccess": True, "message": message, "data": data}
    if meta is not None:
        body["meta"] = meta
    return body


def error_body(message: str, errors: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"isSuccess": False, "message": message, "data": None, "errors": errors or []}


def error_response(
    status_code: int,
    message: str,
    errors: list[dict[str, Any]] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code, content=error_body(message, errors), headers=headers
    )
