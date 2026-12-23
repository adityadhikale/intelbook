"""Template versions (PLAN.md M11, §9.7, §17.2): the specs that write and read the Excel files.

Each release of IntelBook brings its spec files; they are copied into the database on first
use. Until the research team signs a version off (SIGNED_OFF), its copy follows the file.

An Admin may add a compatible version (IB-T1.1 after IB-T1.0): everything the one before has,
unchanged, with new optional columns at the end of its sheets. The code does not know a new
column: on a holdings sheet its value is kept with the line, on any other sheet it is read but
not saved, and the upload says so. A breaking version needs new code, so it comes as a release.

Downloads use the current version. A file is read with its own version, while that is accepted.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.template_version import TemplateVersion
from app.models.user import User
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.clients import _lock_user
from app.template.holdingline import CORE
from app.template.reader import SpecLoader, read_workbook
from app.template.spec import (
    LoadedSpec,
    TemplateSpec,
    TemplateSpecError,
    canonical_json,
    parse_spec,
)
from app.template.writer import TemplateRequest, write_template

logger = logging.getLogger("intelbook.templates")

# Versions the research team has signed off: from then on the stored copy never changes.
SIGNED_OFF: frozenset[str] = frozenset()
MAX_SPEC_BYTES = 1_000_000
# pg_advisory_xact_lock key for changes to the versions ("ibtmpl" in ASCII).
CHANGE_LOCK = 0x69_62_74_6D_70_6C

_reported: set[str] = set()
_parsed: dict[str, TemplateSpec] = {}  # by checksum; a handful of versions ever exist


def number(version: str) -> tuple[int, int]:
    major, minor = version.removeprefix("IB-T").split(".")
    return int(major), int(minor)


@lru_cache(maxsize=16)
def _parse_file(raw: bytes) -> LoadedSpec:
    return parse_spec(raw)


def _files(directory: Path) -> dict[str, tuple[LoadedSpec, bytes]]:
    """The specs that came with this release, each with the text it was read from: what is
    stored and its checksum must come from the same read, as a file can change meanwhile."""
    found: dict[str, tuple[LoadedSpec, bytes]] = {}
    for path in sorted(directory.glob("IB-T*.json")):
        raw = path.read_bytes()
        loaded = _parse_file(raw)
        if loaded.spec.version != path.stem:
            raise TemplateSpecError(f"{path.name} declares version {loaded.spec.version}")
        found[path.stem] = (loaded, raw)
    return found


def _known(shipped: dict[str, LoadedSpec], version: str) -> TemplateSpec | None:
    """The newest spec this release has code for, of the same major version."""
    same = [v for v in shipped if number(v)[0] == number(version)[0]]
    return shipped[max(same, key=number)].spec if same else None


def new_columns(spec: TemplateSpec, known: TemplateSpec | None) -> list[tuple[str, str, str, bool]]:
    """Columns the code does not know: (sheet, key, header, kept with a holdings line)."""
    if known is None:
        return []
    have = {(s.name, c.key, c.type) for s in known.sheets for c in s.columns}
    return [
        (s.name, c.key, c.header, s.apply == "holdings_snapshot")
        for s in spec.sheets
        for c in s.columns
        if (s.name, c.key, c.type) not in have
    ]


def _loaded(row: TemplateVersion, shipped: dict[str, LoadedSpec]) -> LoadedSpec:
    spec = _parsed.get(row.spec_checksum)
    if spec is None:
        spec = parse_spec(canonical_json(row.sheet_definitions)).spec
        _parsed[row.spec_checksum] = spec
    unsaved: dict[str, list[str]] = {}
    for sheet, key, _, kept in new_columns(spec, _known(shipped, row.version_code)):
        if not kept:
            unsaved.setdefault(sheet, []).append(key)
    return LoadedSpec(spec=spec, checksum=row.spec_checksum, unsaved=unsaved)


# --- The versions in use ---------------------------------------------------------------------


async def _lock(db: AsyncSession) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": CHANGE_LOCK})


async def _sync(db: AsyncSession, directory: Path) -> dict[str, LoadedSpec]:
    """Bring the release's specs into the database. Commits when it changed anything, so it is
    called before the work of a request starts."""
    files = await asyncio.to_thread(_files, directory)
    shipped = {code: loaded for code, (loaded, _) in files.items()}
    if not shipped:
        raise TemplateSpecError(f"no template spec in {directory} (set IB_TEMPLATE_SPEC_DIR)")

    async def stored() -> dict[str, tuple[str, uuid.UUID | None]]:
        rows = await db.execute(
            select(
                TemplateVersion.version_code,
                TemplateVersion.spec_checksum,
                TemplateVersion.created_by,
            )
        )
        return {code: (checksum, by) for code, checksum, by in rows}

    def behind(have: dict[str, tuple[str, uuid.UUID | None]]) -> list[str]:
        out = []
        for code, loaded in shipped.items():
            if code not in have:
                out.append(code)
            elif code not in SIGNED_OFF:
                checksum, added_by = have[code]
                if checksum != loaded.checksum:
                    if added_by is None:
                        out.append(code)
                    elif code not in _reported:
                        _reported.add(code)
                        logger.warning(
                            "An Admin added this template version before the release did: "
                            "the release's own is not used",
                            extra={"version": code},
                        )
        return out

    if not behind(await stored()):
        return shipped
    await _lock(db)
    have = await stored()  # another process may have done it while this one waited
    has_current = await db.scalar(
        select(TemplateVersion.id).where(TemplateVersion.is_current.is_(True))
    )
    now = datetime.now(UTC)
    first = max(shipped, key=number)
    for code in behind(have):
        loaded = shipped[code]
        raw = json.loads(files[code][1])
        if code in have:
            row = (
                await db.execute(
                    select(TemplateVersion).where(TemplateVersion.version_code == code)
                )
            ).scalar_one()
            row.sheet_definitions, row.spec_checksum = raw, loaded.checksum
        else:
            # The very first one is current; a later release's version waits for an Admin.
            current = has_current is None and code == first
            db.add(
                TemplateVersion(
                    id=uuid.uuid4(), version_code=code, sheet_definitions=raw,
                    spec_checksum=loaded.checksum, is_current=current, accepted_for_upload=True,
                    activated_at=now if current else None,
                )
            )  # fmt: skip
        logger.info("Template spec stored", extra={"version": code})
    await db.commit()
    return shipped


async def current_spec(db: AsyncSession, directory: Path) -> LoadedSpec:
    """The version downloads are made with. Raises TemplateSpecError when there is none."""
    shipped = await _sync(db, directory)
    row = (
        await db.execute(select(TemplateVersion).where(TemplateVersion.is_current.is_(True)))
    ).scalar_one_or_none()
    if row is None:
        raise TemplateSpecError("no current template version")
    return _loaded(row, shipped)


async def accepted_specs(db: AsyncSession, directory: Path) -> SpecLoader:
    """A loader for the versions a file may have. Any other raises TemplateSpecError (E-101)."""
    shipped = await _sync(db, directory)
    found: dict[str, LoadedSpec] = {}
    for row in (
        await db.execute(
            select(TemplateVersion).where(TemplateVersion.accepted_for_upload.is_(True))
        )
    ).scalars():
        try:
            found[row.version_code] = _loaded(row, shipped)
        except TemplateSpecError:
            logger.exception("Stored template spec", extra={"version": row.version_code})

    def load(version: str) -> LoadedSpec:
        if version not in found:
            raise TemplateSpecError(f"template version {version} is not accepted")
        return found[version]

    return load


# --- Admin -----------------------------------------------------------------------------------


def _view(row: TemplateVersion, by: str | None, known: TemplateSpec | None) -> dict[str, Any]:
    try:
        spec = parse_spec(canonical_json(row.sheet_definitions)).spec
        extra = new_columns(spec, known)
    except TemplateSpecError:
        extra = []
    return {
        "id": str(row.id),
        "version": row.version_code,
        "checksum": row.spec_checksum,
        "isCurrent": row.is_current,
        "acceptedForUpload": row.accepted_for_upload,
        "activatedAt": row.activated_at.isoformat() if row.activated_at else None,
        "createdAt": row.created_at.isoformat(),
        "createdByName": by,
        "fromRelease": row.created_by is None,
        "newColumns": [
            {"sheet": sheet, "header": header, "kept": kept} for sheet, _, header, kept in extra
        ],
    }


async def list_versions(db: AsyncSession, directory: Path) -> list[dict[str, Any]]:
    try:
        shipped = await _sync(db, directory)
    except TemplateSpecError:
        raise AppError(503, "The template is not available. Try again shortly.") from None
    rows = await db.execute(
        select(TemplateVersion, User.full_name).outerjoin(
            User, User.id == TemplateVersion.created_by
        )
    )
    views = [_view(row, by, _known(shipped, row.version_code)) for row, by in rows]
    return sorted(views, key=lambda v: number(v["version"]), reverse=True)


def problems(new: TemplateSpec, old: TemplateSpec) -> list[str]:
    """What makes `new` more than `old` with optional columns added at the end of its sheets."""
    out: list[str] = []
    if new.max_data_rows != old.max_data_rows:
        out.append("The row limit cannot change.")
    if new.sheet_asset_classes != old.sheet_asset_classes:
        out.append("The asset classes of a sheet cannot change.")
    for name, value_list in old.lists.items():
        other = new.lists.get(name)
        if other is None or other.model_dump(exclude={"description"}) != value_list.model_dump(
            exclude={"description"}
        ):
            out.append(f"List {name} cannot change.")
    for name in new.lists.keys() - old.lists.keys():
        if new.lists[name].source != "enum":
            out.append(f"New list {name} must be a fixed list of values.")
        values = {v.value.casefold(): v for v in new.lists[name].values}
        if len({v.label.casefold() for v in new.lists[name].values}) != len(new.lists[name].values):
            out.append(f"New list {name}: two labels differ only in capital letters.")
        for item in new.lists[name].values:
            if values.get(item.label.casefold(), item) is not item:
                out.append(
                    f"New list {name}: '{item.label}' is the label of one value and another."
                )
    if [s.name for s in new.sheets] != [s.name for s in old.sheets]:
        return [*out, "The sheets, their names and their order cannot change."]
    taken = CORE | {c.key for s in old.sheets for c in s.columns}
    for sheet, before in zip(new.sheets, old.sheets, strict=True):
        free = {"columns", "purpose"}
        if sheet.model_dump(exclude=free) != before.model_dump(exclude=free):
            out.append(f"{sheet.name}: the sheet's role, rule and key cannot change.")
        for index, column in enumerate(before.columns):
            now = sheet.columns[index] if index < len(sheet.columns) else None
            if now is None or now.model_dump(exclude={"rule"}) != column.model_dump(
                exclude={"rule"}
            ):
                out.append(
                    f"{sheet.name}: column '{column.header}' must stay as it is, in its place."
                )
                break
        else:
            for column in sheet.columns[len(before.columns) :]:
                if column.required:
                    out.append(f"{sheet.name}: new column '{column.header}' must be optional.")
                if column.system:
                    out.append(f"{sheet.name}: '{column.header}' cannot be a system column.")
                if column.key in taken:
                    out.append(
                        f"{sheet.name}: the key '{column.key}' of new column '{column.header}' "
                        "already has a meaning. Use another key."
                    )
    return out


def _try_out(loaded: LoadedSpec) -> None:
    """A blank file made with the new version must read back as the template."""
    version = loaded.spec.version
    request = TemplateRequest(mode="blank", exported_by="check", now=datetime.now(UTC))
    result = read_workbook(write_template(loaded, request), lambda _: loaded)
    if (issue := result.structure_issue) is not None:
        raise ValueError(f"{version}: {issue.message}")


def _invalid(messages: list[str]) -> AppError:
    return AppError(
        422,
        messages[0] if len(messages) == 1 else f"{messages[0]} (and {len(messages) - 1} more)",
        [{"code": "SPEC_INVALID", "detail": m} for m in messages[:50]],
    )


def _event(
    ctx: RequestInfo, auth: AuthContext, row: TemplateVersion,
    before: dict[str, Any] | None, after: dict[str, Any],
) -> AuditEvent:  # fmt: skip
    return AuditEvent(
        event_type="TEMPLATE_VERSION_CHANGE", entity_type="template_version", entity_id=row.id,
        user_id=auth.user.id, session_id=auth.session.id, before_state=before, after_state=after,
        ip_address=ctx.ip_address, user_agent=ctx.user_agent, request_id=ctx.request_id,
    )  # fmt: skip


def _state(row: TemplateVersion) -> dict[str, Any]:
    return {
        "version": row.version_code,
        "is_current": row.is_current,
        "accepted_for_upload": row.accepted_for_upload,
    }


async def add_version(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, directory: Path, data: dict[str, Any]
) -> str:
    """Add a compatible version: accepted for upload, not yet current. Returns its code."""
    try:
        # Refuses NaN and Infinity, text that is not valid Unicode, and nesting without end.
        json.dumps(data, allow_nan=False)
        raw = canonical_json(data)
        if len(raw) > MAX_SPEC_BYTES:
            raise _invalid(["The spec is too large (max 1 MB)."])
        if b"\\u0000" in raw:
            raise ValueError("NUL character")
        loaded = parse_spec(raw)
    except TemplateSpecError as exc:
        raise _invalid(str(exc).removeprefix("template spec is not valid: ").split("; ")) from None
    except (ValueError, RecursionError):
        raise _invalid(["The file is not a valid template spec."]) from None
    try:
        await _sync(db, directory)
    except TemplateSpecError:
        raise AppError(503, "The template is not available. Try again shortly.") from None
    await _lock_user(db, auth.user.id)
    await _lock(db)
    version = loaded.spec.version
    rows = list((await db.execute(select(TemplateVersion))).scalars())
    if any(r.version_code == version for r in rows):
        raise AppError(409, f"{version} already exists. A version is never changed: add the next.",
                       [{"code": "DUPLICATE"}])  # fmt: skip
    newest = max(rows, key=lambda r: number(r.version_code))
    if number(version)[0] != number(newest.version_code)[0]:
        raise _invalid([f"{version} is a breaking version. It comes with a release of IntelBook."])
    if number(version) < number(newest.version_code):
        raise _invalid([f"The new version must come after {newest.version_code}."])
    found = problems(loaded.spec, parse_spec(canonical_json(newest.sheet_definitions)).spec)
    if found:
        raise _invalid(found)
    try:
        await asyncio.to_thread(_try_out, loaded)
    except Exception:
        logger.exception("A new template spec could not be used", extra={"version": version})
        raise _invalid(["A template could not be made with this spec."]) from None
    row = TemplateVersion(
        id=uuid.uuid4(), version_code=version, sheet_definitions=data,
        spec_checksum=loaded.checksum, is_current=False, accepted_for_upload=True,
        created_by=auth.user.id,
    )  # fmt: skip
    db.add(row)
    await db.flush()
    after = {**_state(row), "spec_checksum": row.spec_checksum}
    await write_audit(db, _event(ctx, auth, row, None, after))
    await db.commit()
    return version


async def change_version(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, version_id: uuid.UUID, *,
    make_current: bool, accepted: bool | None,
) -> None:  # fmt: skip
    """Make a version current (which also accepts it), or accept or stop accepting its files."""
    await _lock_user(db, auth.user.id)
    await _lock(db)
    rows = {
        r.id: r
        for r in (
            await db.execute(
                select(TemplateVersion).execution_options(populate_existing=True)
            )
        ).scalars()
    }  # fmt: skip
    row = rows.get(version_id)
    if row is None:
        raise AppError(404, "Template version not found.")
    if accepted is False and (make_current or row.is_current):
        raise AppError(
            409, "The current version is always accepted. Make another version current first.",
            [{"code": "IS_CURRENT"}],
        )  # fmt: skip
    if make_current:
        try:
            parse_spec(canonical_json(row.sheet_definitions))
        except TemplateSpecError:
            raise AppError(409, "This version cannot be used by this release.") from None
    before = _state(row)
    if make_current and not row.is_current:
        old = next((r for r in rows.values() if r.is_current), None)
        if old is not None:
            before["replaces"] = old.version_code
            old.is_current = False
            await db.flush()  # one current version at every step
        row.is_current, row.accepted_for_upload = True, True
        row.activated_at = datetime.now(UTC)
    elif accepted is not None:
        row.accepted_for_upload = accepted
    after = _state(row)
    if {k: before[k] for k in after} == after:
        await db.rollback()  # nothing changed: let go of the locks
        return
    await db.flush()
    await write_audit(db, _event(ctx, auth, row, before, after))
    await db.commit()
