"""The three IntelBook roles (PLAN.md §5) and their order."""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    VIEWER = "viewer"
    ANALYST = "analyst"
    ADMIN = "admin"


ROLE_RANK = {Role.VIEWER: 1, Role.ANALYST: 2, Role.ADMIN: 3}


def role_allows(user_role: Role, minimum: Role) -> bool:
    """`require_role(Role.ANALYST)` admits Analysts and Admins; ADMIN admits Admins only."""
    return ROLE_RANK[user_role] >= ROLE_RANK[minimum]


# PLAN.md §16 permission matrix, as the lowest role allowed. The web app's `can()` reads the
# list from /auth/me to hide controls; the backend still checks every route itself.
PERMISSIONS: dict[str, Role] = {
    "view_client_data": Role.VIEWER,
    "view_advisory": Role.VIEWER,
    "generate_reports": Role.VIEWER,
    "view_reconciliation_notes": Role.ANALYST,
    "view_full_external_refs": Role.ANALYST,
    "download_template": Role.ANALYST,
    "upload_template": Role.ANALYST,
    "edit_in_portal": Role.ANALYST,
    "create_client": Role.ANALYST,
    "soft_delete_line": Role.ANALYST,
    "write_advisory": Role.ANALYST,
    "write_firm_views": Role.ANALYST,
    "set_client_fees": Role.ANALYST,
    "create_unverified_instrument": Role.ANALYST,
    "view_market_data_status": Role.ANALYST,
    "override_stale_file": Role.ADMIN,
    "soft_delete_client": Role.ADMIN,
    "restore_items": Role.ADMIN,
    "manage_products": Role.ADMIN,
    "manage_instruments": Role.ADMIN,
    "manage_users": Role.ADMIN,
    "manage_templates": Role.ADMIN,
    "manage_settings": Role.ADMIN,
    "view_audit_log": Role.ADMIN,
    "reveal_pan": Role.ADMIN,
    "rerun_market_data": Role.ADMIN,
}


def permissions_for(role: Role) -> list[str]:
    return sorted(name for name, minimum in PERMISSIONS.items() if role_allows(role, minimum))
