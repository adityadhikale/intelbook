"""Default deny: every route must declare its access (PLAN.md §16, §26.2)."""

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from app.api.deps import Role, public, require_role, role_allows
from app.api.route_guard import UnguardedRouteError, check_routes, declared_routes


def test_real_app_passes_the_check(app: FastAPI) -> None:
    check_routes(app)
    assert len(list(declared_routes(app))) > 80  # the check really sees the routes


def test_route_without_access_fails_startup() -> None:
    app = FastAPI()

    @app.get("/open")
    async def open_route() -> None:
        return None

    with pytest.raises(UnguardedRouteError, match="GET /open: no access declared"):
        check_routes(app)


def test_route_with_both_public_and_role_fails() -> None:
    app = FastAPI()

    @app.get("/mixed", dependencies=[public(), require_role(Role.ADMIN)])
    async def mixed() -> None:
        return None

    with pytest.raises(UnguardedRouteError, match="conflicting access"):
        check_routes(app)


def test_router_level_access_counts() -> None:
    app = FastAPI()
    router = APIRouter(dependencies=[require_role(Role.ANALYST)])

    @router.get("/clients")
    async def clients() -> None:
        return None

    app.include_router(router)
    check_routes(app)


def test_an_open_route_inside_included_routers_is_found() -> None:
    app, outer, inner = FastAPI(), APIRouter(prefix="/outer"), APIRouter(prefix="/inner")

    @inner.get("/open")
    async def open_route() -> None:
        return None

    outer.include_router(inner)
    app.include_router(outer, prefix="/api")
    with pytest.raises(UnguardedRouteError, match="GET /api/outer/inner/open: no access"):
        check_routes(app)


def test_role_protected_route_refuses_until_login_exists() -> None:
    app = FastAPI()

    @app.get("/admin", dependencies=[require_role(Role.ADMIN)])
    async def admin() -> dict[str, str]:
        return {"ok": "yes"}

    from app.core.errors import register_error_handlers

    register_error_handlers(app)
    response = TestClient(app).get("/admin")
    assert response.status_code == 401
    assert response.json()["isSuccess"] is False


@pytest.mark.parametrize(
    ("user", "minimum", "allowed"),
    [
        (Role.ADMIN, Role.ADMIN, True),
        (Role.ADMIN, Role.ANALYST, True),
        (Role.ADMIN, Role.VIEWER, True),
        (Role.ANALYST, Role.ADMIN, False),
        (Role.ANALYST, Role.ANALYST, True),
        (Role.ANALYST, Role.VIEWER, True),
        (Role.VIEWER, Role.ADMIN, False),
        (Role.VIEWER, Role.ANALYST, False),
        (Role.VIEWER, Role.VIEWER, True),
    ],
)
def test_role_ranking(user: Role, minimum: Role, allowed: bool) -> None:
    assert role_allows(user, minimum) is allowed
