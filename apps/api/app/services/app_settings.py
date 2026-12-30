"""Admin → Settings: the ib_settings values an Admin may change (PLAN.md M11, §18.10).

`SPECS` says what each key means, its limits and whether anything reads it yet. A setting
nothing reads is shown but refused on save, so a change never looks effective when it is not.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.setting import Setting
from app.models.user import User
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo, require_recent_mfa

PHASE_2 = "Not in use yet: arrives with prices and returns (Phase 2)."


@dataclass(frozen=True)
class Spec:
    label: str
    group: str
    unit: str
    default: int | float | bool
    low: Decimal = Decimal(0)
    high: Decimal = Decimal(0)
    places: int = 0  # decimal places allowed
    note: str | None = None  # why it cannot be changed; None = editable


def _pct(label: str, group: str, default: float, note: str | None = None) -> Spec:
    return Spec(label, group, "%", default, Decimal(0), Decimal(1000), 2, note)


CHECKS, MATCHING, ACCESS, UPLOADS, RETURNS, LIMITS = (
    "Upload checks", "Instrument matching", "Sign-in and access", "Uploads and accounts",
    "Prices and returns", "Concentration limits (0 = no limit)",
)  # fmt: skip


def _limit(label: str) -> Spec:
    return Spec(label, LIMITS, "%", 0, Decimal(0), Decimal(100), 2)


SPECS: dict[str, Spec] = {
    "qty_price_tolerance_pct": _pct("Quantity x price tolerance", CHECKS, 1),
    "pms_tieout_tolerance_pct": _pct("PMS tie-out tolerance", CHECKS, 0.5),
    "pms_tieout_tolerance_abs_inr": Spec(
        "PMS tie-out tolerance (amount)", CHECKS, "₹", 1000, Decimal(0), Decimal(10_000_000), 2
    ),
    "value_move_warning_pct": _pct("Holding value move", CHECKS, 20),
    "account_move_warning_pct": _pct("Account total move", CHECKS, 30),
    "max_snapshot_age_days": Spec(
        "Oldest As-of Date without a warning", CHECKS, "days", 370, Decimal(1), Decimal(3650)
    ),
    "fuzzy_auto_threshold": Spec(
        "Score for a one-click match", MATCHING, "of 100", 90, Decimal(1), Decimal(100)
    ),
    "fuzzy_candidate_threshold": Spec(
        "Score to show candidates", MATCHING, "of 100", 75, Decimal(1), Decimal(100)
    ),
    "stale_account_days": Spec(
        "Account is stale after", UPLOADS, "days", 35, Decimal(1), Decimal(365)
    ),
    "upload_max_mb": Spec("Largest upload", UPLOADS, "MB", 25, Decimal(1), Decimal(25)),
    "upload_max_rows": Spec(
        "Most rows per sheet", UPLOADS, "rows", 20000, note="Set by the template version."
    ),
    "upload_review_expiry_days": Spec(
        "Discard uploads left in review after", UPLOADS, "days", 14, Decimal(1), Decimal(365)
    ),
    # At least the access token's life; at most the absolute session limit (12 hours).
    "idle_timeout_minutes": Spec(
        "Sign out after no activity", ACCESS, "minutes", 120, Decimal(15), Decimal(720)
    ),
    "client_access_restriction_enabled": Spec(
        "Limit users to chosen clients", ACCESS, "", False,
        note="Not in use yet: every user can see every client.",
    ),
    "fx_deviation_pct": _pct("FX rate deviation", RETURNS, 2, PHASE_2),
    "stale_price_days": Spec(
        "Price is stale after", RETURNS, "trading days", 5, Decimal(1), Decimal(30)
    ),
    "boundary_tolerance_days": Spec(
        "Period boundary tolerance", RETURNS, "days", 7, Decimal(0), Decimal(31)
    ),
    "single_stock_limit_pct": _limit("Largest share of one stock"),
    "sector_limit_pct": _limit("Largest share of one sector"),
    "fund_house_limit_pct": _limit("Largest share of one fund house"),
}  # fmt: skip


async def whole_number(db: AsyncSession, key: str) -> int:
    """A whole-number setting for the code that uses it; the default if missing or unusable."""
    spec = SPECS[key]
    value = (await db.execute(select(Setting.value).where(Setting.key == key))).scalar_one_or_none()
    if (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and spec.low <= value <= spec.high
    ):
        return int(value)
    return int(spec.default)


async def decimal_number(db: AsyncSession, key: str) -> Decimal:
    """A setting that may have decimals; the default if missing or unusable."""
    spec = SPECS[key]
    value = (await db.execute(select(Setting.value).where(Setting.key == key))).scalar_one_or_none()
    if isinstance(value, int | float) and not isinstance(value, bool):
        number = Decimal(str(value))
        if spec.low <= number <= spec.high:
            return number
    return Decimal(str(spec.default))


def _view(key: str, spec: Spec, row: Setting, name: str | None) -> dict[str, Any]:
    editable = spec.note is None
    return {
        "key": key,
        "label": spec.label,
        "group": spec.group,
        "description": row.description,
        "unit": spec.unit,
        "value": row.value,
        "default": spec.default,
        "editable": editable,
        "note": spec.note,
        "min": float(spec.low) if editable else None,
        "max": float(spec.high) if editable else None,
        "decimals": spec.places,
        "updatedByName": name,
        "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
    }


async def list_settings(db: AsyncSession) -> list[dict[str, Any]]:
    rows = await db.execute(
        select(Setting, User.full_name).outerjoin(User, User.id == Setting.updated_by)
    )
    found = {row.key: (row, name) for row, name in rows}
    return [_view(key, spec, *found[key]) for key, spec in SPECS.items() if key in found]


def _problem(key: str, detail: str) -> dict[str, str]:
    return {"code": "SETTING_INVALID", "field": key, "detail": detail}


def _checked(key: str, value: int | float) -> tuple[int | float | None, str | None]:
    """(value to store, None) or (None, what is wrong)."""
    spec = SPECS.get(key)
    if spec is None:
        return None, "This setting does not exist."
    if spec.note is not None:
        return None, f"{spec.label} cannot be changed. {spec.note}"
    if isinstance(value, float) and not math.isfinite(value):
        return None, "Enter a number."
    number = Decimal(str(value))
    if not spec.low <= number <= spec.high:
        return None, f"{spec.label} must be between {spec.low:,} and {spec.high:,}."
    if number != round(number, spec.places):
        what = f"at most {spec.places} decimal places" if spec.places else "a whole number"
        return None, f"{spec.label} must be {what}."
    return (int(number) if number == int(number) else float(number)), None


async def update_settings(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, values: Mapping[str, int | float]
) -> int:
    """Save the values given, all or none. Returns how many really changed."""
    require_recent_mfa(auth)  # §22.2
    wanted: dict[str, int | float] = {}
    problems: list[dict[str, str]] = []
    for key, value in values.items():
        stored, problem = _checked(key, value)
        if problem is not None:
            problems.append(_problem(key, problem))
        elif stored is not None:
            wanted[key] = stored
    if problems:
        raise AppError(422, problems[0]["detail"], problems)
    # Every row, in one order: two Admins saving at once wait for each other, and the
    # cross-check below sees both match scores as they will be stored.
    rows = {
        row.key: row
        for row in (
            await db.execute(select(Setting).order_by(Setting.key).with_for_update())
        ).scalars()
    }
    missing = [key for key in wanted if key not in rows]
    if missing:
        raise AppError(404, "This setting does not exist.", [_problem(missing[0], "Not found.")])

    after = {key: row.value for key, row in rows.items()} | wanted
    auto, candidate = after.get("fuzzy_auto_threshold"), after.get("fuzzy_candidate_threshold")
    if (
        wanted.keys() & {"fuzzy_auto_threshold", "fuzzy_candidate_threshold"}
        and auto is not None
        and candidate is not None
        and candidate > auto
    ):
        detail = "The score to show candidates cannot be above the score for a one-click match."
        raise AppError(422, detail, [_problem("fuzzy_candidate_threshold", detail)])

    changed = sorted(key for key, value in wanted.items() if rows[key].value != value)
    if not changed:
        await db.rollback()  # let go of the locks
        return 0
    before = {key: rows[key].value for key in changed}
    now = datetime.now(UTC)
    for key in changed:
        rows[key].value = wanted[key]
        rows[key].updated_by, rows[key].updated_at = auth.user.id, now
    await db.flush()
    await write_audit(
        db,
        AuditEvent(
            event_type="SETTINGS_CHANGE",
            entity_type="setting",
            user_id=auth.user.id,
            session_id=auth.session.id,
            before_state=before,
            after_state={key: wanted[key] for key in changed},
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            request_id=ctx.request_id,
        ),
    )
    await db.commit()
    return len(changed)
