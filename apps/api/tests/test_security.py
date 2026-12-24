"""Security cases that need no database (PLAN.md §22.8, §26.5). Synthetic data only."""

from __future__ import annotations

import re
import zipfile
from io import BytesIO

import pytest
from fastapi import FastAPI

from app.api.route_guard import declared_routes
from app.core.errors import AppError
from app.router import API_PREFIX
from app.services import uploads
from app.template.reader import read_workbook
from app.template.writer import TemplateRequest, write_template
from tests.test_template_validate import loader

# Sign-in, one-time links, health, and files (which need a signed link).
PUBLIC = {
    "GET /health", "GET /health/ready", "GET /files/{path:path}", "POST /auth/token",
    "POST /auth/mfa/verify", "POST /auth/mfa/enroll", "POST /auth/mfa/confirm",
    "POST /auth/refresh", "POST /auth/invite/accept", "POST /auth/password/reset",
}  # fmt: skip
# Their own sign-in, and asking for a report (PLAN.md §5.2).
VIEWER_WRITES = {
    "POST /auth/logout", "POST /auth/password/change", "DELETE /auth/sessions/{session_id}",
    "POST /clients/{client_id}/reports",
}  # fmt: skip


def _routes(app: FastAPI, access: str) -> set[str]:
    return {
        f"{method} {path.removeprefix(API_PREFIX)}"
        for methods, path, found in declared_routes(app)
        if found == {access}
        for method in methods
    }


def test_the_open_routes_are_exactly_these(app: FastAPI) -> None:
    """A new open route has to be added here on purpose."""
    assert _routes(app, "public") == PUBLIC


def test_a_viewer_can_send_only_these(app: FastAPI) -> None:
    writes = {r for r in _routes(app, "viewer") if not r.startswith("GET ")}
    assert writes == VIEWER_WRITES


def test_the_limits_are_the_plans(app: FastAPI) -> None:
    limits = {k: (v.limit, v.window) for k, v in app.state.rate_limits.items()}
    assert limits["login"] == (10, 60)
    assert limits["user"] == (600, 60)
    assert limits["upload"] == (10, 60)
    assert limits["report"] == (20, 3600)


def test_a_zip_bomb_is_refused_before_it_is_unpacked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uploads, "MAX_UNPACKED", 1024 * 1024)
    out = BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", b"0" * (2 * 1024 * 1024))
    assert len(out.getvalue()) < 10_000
    with pytest.raises(AppError) as exc:
        uploads.check_file("a.xlsx", out.getvalue(), 25)
    assert exc.value.status_code == 413


def test_xml_entities_in_a_file_are_refused() -> None:
    """An entity that names a file on the server, or grows without end, is never expanded."""
    good = write_template(loader("IB-T1.0"), TemplateRequest(client_code="CCL-000001"))
    bomb = b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "CANARY-TEXT"><!ENTITY b "&a;&a;&a;">]>'
    for part in ("xl/workbook.xml", "xl/worksheets/sheet3.xml"):
        out = BytesIO()
        with zipfile.ZipFile(BytesIO(good)) as src, zipfile.ZipFile(out, "w") as dst:
            assert part in src.namelist()
            for item in src.infolist():
                data = src.read(item.filename)
                if item.filename == part:
                    data = bomb + re.sub(rb"^<\?xml[^>]*\?>", b"", data)
                    data = re.sub(rb"<(t|v)([^>]*)>[^<]*</", rb"<\1\2>&b;</", data)
                dst.writestr(item, data)
        result = read_workbook(out.getvalue(), loader)
        # Only this: the file was refused, not read and found wanting.
        assert [i.code for i in result.issues] == ["E-001"], part
        assert not result.sheets, part
