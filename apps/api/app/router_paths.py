"""URL prefixes shared by the router and the endpoints (PLAN.md §17.1)."""

API_PREFIX = "/api/v1/intelbook"
# The refresh cookie is sent only to this path (PLAN.md M1).
AUTH_PATH = f"{API_PREFIX}/auth"
