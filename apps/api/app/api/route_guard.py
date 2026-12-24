"""Startup check: every API route must declare its access (default deny, PLAN.md §16)."""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts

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


def declared_routes(app: FastAPI) -> Iterator[tuple[list[str], str, set[str]]]:
    """(methods, path, declared access) of every API route, with those of included routers:
    `app.routes` alone holds an included router as one entry, not its routes."""
    for context in iter_route_contexts(app.routes):
        if isinstance(context.original_route, APIRoute):
            yield (
                sorted(context.methods or ()),
                context.path or "",
                _declared_access(context.dependant),
            )


def check_routes(app: FastAPI) -> None:
    """Raise if any APIRoute lacks access, or declares both public and a role."""
    problems: list[str] = []
    # OpenAPI and docs routes are not API routes: FastAPI adds them and prod switches them off.
    for methods, path, access in declared_routes(app):
        name = f"{','.join(methods)} {path}"
        if not access:
            problems.append(f"{name}: no access declared")
        elif len(access) > 1:
            problems.append(f"{name}: conflicting access {sorted(access)}")
    if problems:
        raise UnguardedRouteError(
            "Every route needs public() or require_role(...):\n  " + "\n  ".join(problems)
        )
