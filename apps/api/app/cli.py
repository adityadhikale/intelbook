"""IntelBook command line: python -m app.cli <command>.

Commands:
  bootstrap-db   Create/refresh the ib_owner and ib_app roles, grants and extensions.
                 Runs as the admin role (IB_DATABASE_ADMIN_URL). Prints no secrets.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from app.core.config import get_settings
from app.db.bootstrap import BootstrapError, bootstrap


def _bootstrap_db(args: argparse.Namespace) -> int:
    settings = get_settings()
    admin_url = settings.database_admin_url
    owner_password = settings.owner_password
    app_password = settings.app_password
    if not (admin_url and owner_password and app_password):
        missing = [
            name
            for name, value in (
                ("IB_DATABASE_ADMIN_URL", admin_url),
                ("IB_OWNER_PASSWORD", owner_password),
                ("IB_APP_PASSWORD", app_password),
            )
            if not value
        ]
        print(f"Missing settings: {', '.join(missing)}", file=sys.stderr)
        return 2
    try:
        report = asyncio.run(
            bootstrap(
                admin_url,
                owner_password,
                app_password,
                databases=args.database or ["postgres"],
                create_missing=args.create_missing,
            )
        )
    except BootstrapError as exc:
        print(f"Bootstrap failed: {exc}", file=sys.stderr)
        return 1
    for line in report:
        print(line)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    boot = sub.add_parser("bootstrap-db", help="Create roles, grants and extensions")
    boot.add_argument(
        "--database", action="append", help="Database to prepare (repeatable). Default: postgres"
    )
    boot.add_argument(
        "--create-missing", action="store_true", help="Create listed databases if missing"
    )
    args = parser.parse_args(argv)
    if args.command == "bootstrap-db":
        return _bootstrap_db(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
