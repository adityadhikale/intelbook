"""Startup check: every API route must declare its access (default deny, PLAN.md §16)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from app.api.deps import access_of


class UnguardedRouteError(RuntimeError):
    pass


def _declared_access(dependant: Dependant) -> set[str]:
    found: set[str] = set()
    for dep in dependant.dependencies:
        access = access_of(dep.call)
        if access is not None:
            found.add(access)
        found |= _declared_access(dep)
    return found


def check_routes(app: FastAPI) -> None:
    """Raise if any APIRoute lacks access, or declares both public and a role."""
    problems: list[str] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue  # OpenAPI and docs routes are added by FastAPI and switched off in prod
        access = _declared_access(route.dependant)
        methods = ",".join(sorted(route.methods or ()))
        if not access:
            problems.append(f"{methods} {route.path}: no access declared")
        elif len(access) > 1:
            problems.append(f"{methods} {route.path}: conflicting access {sorted(access)}")
    if problems:
        raise UnguardedRouteError(
            "Every route needs public() or require_role(...):\n  " + "\n  ".join(problems)
        )
