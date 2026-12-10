"""IntelBook command line: python -m app.cli <command>.

Commands:
  bootstrap-db   Create/refresh the ib_owner and ib_app roles, grants and extensions.
                 Runs as the admin role (IB_DATABASE_ADMIN_URL). Prints no secrets.
  verify-audit   Verify the audit log hash chain as ib_app (IB_DATABASE_URL). Prints a JSON
                 summary. Exit 0: intact; 1: chain broken; 2: settings missing or invalid;
                 3: could not run (e.g. database down). --record appends AUDIT_CHAIN_VERIFIED.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.db.bootstrap import BootstrapError, bootstrap
from app.db.session import session_factory
from app.services.audit import ChainReport, record_verification, verify_chain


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


EXIT_CHAIN_BROKEN = 1
EXIT_SETTINGS = 2
EXIT_COULD_NOT_RUN = 3


async def _verify_audit(database_url: str, record: bool) -> ChainReport:
    engine = create_async_engine(database_url, pool_size=1, max_overflow=0)
    try:
        async with session_factory(engine)() as session:
            report = await verify_chain(session)
            if record:
                await record_verification(session, report)
                await session.commit()
        return report
    finally:
        await engine.dispose()


def _verify_audit_command(args: argparse.Namespace) -> int:
    database_url = get_settings().database_url
    if not database_url:
        print("Missing settings: IB_DATABASE_URL", file=sys.stderr)
        return 2
    try:
        report = asyncio.run(_verify_audit(database_url, record=args.record))
    except Exception as exc:
        # Distinct from a broken chain (1), so alerting can tell an outage from tampering.
        print(f"Audit verification could not run: {type(exc).__name__}", file=sys.stderr)
        return EXIT_COULD_NOT_RUN
    print(json.dumps(report.summary()))
    return 0 if report.ok else EXIT_CHAIN_BROKEN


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
    verify = sub.add_parser("verify-audit", help="Verify the audit log hash chain")
    verify.add_argument(
        "--record",
        action="store_true",
        help="Append an AUDIT_CHAIN_VERIFIED event with the result (nightly job)",
    )
    args = parser.parse_args(argv)
    commands = {"bootstrap-db": _bootstrap_db, "verify-audit": _verify_audit_command}
    try:
        return commands[args.command](args)
    except ValidationError as exc:
        # Names only: settings values (passwords, URLs) are never printed.
        fields = ", ".join(
            ".".join(str(p) for p in err["loc"]) or "settings" for err in exc.errors()
        )
        print(f"Settings are not valid: {fields}", file=sys.stderr)
        return EXIT_SETTINGS
    except (Exception, KeyboardInterrupt) as exc:
        print(f"Command could not run: {type(exc).__name__}", file=sys.stderr)
        return EXIT_COULD_NOT_RUN


if __name__ == "__main__":
    sys.exit(main())
