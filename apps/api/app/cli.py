"""IntelBook command line: python -m app.cli <command>.

Commands:
  bootstrap-db   Create/refresh the ib_owner and ib_app roles, grants and extensions.
                 Runs as the admin role (IB_DATABASE_ADMIN_URL). Prints no secrets.
  verify-audit   Verify the audit log hash chain as ib_app (IB_DATABASE_URL). Prints a JSON
                 summary. Exit 0: intact; 1: chain broken; 2: settings missing or invalid;
                 3: could not run (e.g. database down). --record appends AUDIT_CHAIN_VERIFIED.
  create-admin   Invite the first Admin (--email, --name). Refused once an Admin with MFA
                 exists; after that, invite users from Admin -> Users.
  export-openapi Write the OpenAPI schema for the web app's generated client.
  template-blank Write a blank Excel template (--out FILE or folder, optional --client-code).
  template-docs  Write docs/template-spec.md from the template spec JSON.
  report-samples Write a made-up PDF and Excel client report into a folder (--out FOLDER).
  load-instruments  Load the instrument master from a file you supply (--source nse|bse|amfi
                 --file PATH). Reads the file from disk; downloads nothing. Safe to repeat.
  load-market-data  Load a file of prices (nse, bse, amfi), rates (fbil: Date, Currency, Rate),
                 benchmark values (benchmarks: Date, Benchmark, Value) or market holidays
                 (holidays: Date, Description). Rates are rupees for ONE unit.
  check-storage  Store and read back a small test file in Supabase Storage, and check that the
                 buckets are private. The test files stay: IntelBook never deletes a file.
  reconcile-sheet  Write the empty Excel sheet for the figures of the old workbook
                 (--file TEMPLATE or --client CODE, --out FILE). See docs/reconciliation.md.
  reconcile      Compare them with a filled template (--file: nothing is saved, no database)
                 or with the database (--client: read only). Prints counts only, never names or
                 amounts; the differences are in the Excel report (--out FILE). Exit 0: all
                 agrees; 1: something differs or is missing; 2: wrong input; 3: could not run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
import warnings
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.core.security.crypto import FieldCipher
from app.core.security.tokens import TokenService
from app.db.bootstrap import BootstrapError, bootstrap
from app.db.session import session_factory
from app.models.market import RUN_SOURCES
from app.services.audit import ChainReport, record_verification, verify_chain
from app.services.auth import AuthServices, bootstrap_admin
from app.services.email import ConsoleEmailSender
from app.services.instrument_seed import PARSERS, load_records, read_text
from app.services.instrument_seed import SOURCES as SEED_SOURCES
from app.template.spec import TemplateSpecError

if TYPE_CHECKING:
    from app.reconcile.compare import Actual
    from app.template.reader import Issue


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
EXIT_NOT_RECONCILED = 1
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


async def _create_admin(email: str, full_name: str) -> str:
    settings = get_settings()
    if not settings.database_url:
        raise SystemExit("Missing settings: IB_DATABASE_URL")
    engine = create_async_engine(settings.database_url, pool_size=1, max_overflow=0)
    services = AuthServices(
        tokens=TokenService(settings.jwt_secret, settings.jwt_kid, settings.jwt_old_secrets),
        cipher=FieldCipher(
            settings.field_encryption_key, settings.field_key_version, settings.field_old_keys
        ),
        email=ConsoleEmailSender(settings.email_from),
        web_origin=settings.web_origin,
    )
    try:
        async with session_factory(engine)() as db:
            return await bootstrap_admin(db, services, email, full_name)
    finally:
        await engine.dispose()


async def _load_instruments(source: str, path: Path) -> dict[str, object]:
    settings = get_settings()
    if not settings.database_url:
        raise SystemExit("Missing settings: IB_DATABASE_URL")
    records = PARSERS[source](read_text(path))
    engine = create_async_engine(settings.database_url, pool_size=1, max_overflow=0)
    try:
        async with session_factory(engine)() as db:
            report = await load_records(db, source, records)
        return report.summary()
    finally:
        await engine.dispose()


async def _load_market_data(source: str, data: bytes, day: date | None) -> tuple[bool, str]:
    from app.services.marketdata.service import load_file

    settings = get_settings()
    if not settings.database_url:
        raise SystemExit("Missing settings: IB_DATABASE_URL")
    engine = create_async_engine(settings.database_url, pool_size=1, max_overflow=0)
    try:
        return await load_file(session_factory(engine), source, day, data)
    finally:
        await engine.dispose()


def _load_market_data_command(args: argparse.Namespace) -> int:
    if args.source in ("nse", "bse") and args.date is None:
        print("--date is needed for nse and bse: the trading day of the file", file=sys.stderr)
        return EXIT_SETTINGS
    worked, message = asyncio.run(
        _load_market_data(args.source, Path(args.file).read_bytes(), args.date)
    )
    print(message, file=sys.stdout if worked else sys.stderr)
    return 0 if worked else 1


async def _check_storage() -> list[str]:
    """What is wrong with the buckets, or nothing."""
    from app.storage.file_store import FileStoreError, SupabaseStorageFileStore, file_store

    store = file_store(get_settings())
    if not isinstance(store, SupabaseStorageFileStore):
        return ["IB_FILE_STORE is not supabase."]
    problems = []
    data = b"IntelBook storage check"
    for bucket in ("ib-uploads", "ib-reports"):
        path = f"{bucket}/check/{date.today().year}/{uuid.uuid4()}.txt"
        try:
            await store.put(path, data, "text/plain")
            if await store.get(path) != data:
                problems.append(f"{bucket}: the file came back changed.")
            if await store.is_public(path):
                problems.append(f"{bucket}: the bucket is PUBLIC. Make it private now.")
            try:
                await store.put(path, b"other", "text/plain")
                problems.append(f"{bucket}: a stored file could be overwritten.")
            except FileStoreError as exc:
                if "already exists" not in str(exc):
                    problems.append(f"{bucket}: {exc}.")
            try:
                await store.get(f"{bucket}/check/{uuid.uuid4()}.txt")
            except FileStoreError as exc:
                if str(exc) != "File not found":
                    problems.append(f"{bucket}: a missing file: {exc}.")
        except FileStoreError as exc:
            problems.append(f"{bucket}: {exc}.")
    return problems


def _check_storage_command(args: argparse.Namespace) -> int:
    problems = asyncio.run(_check_storage())
    print("\n".join(problems) or "Storage works, and both buckets are private.")
    return 1 if problems else 0


def _load_instruments_command(args: argparse.Namespace) -> int:
    path = Path(args.file)
    if not path.is_file():
        print("The file was not found.", file=sys.stderr)
        return EXIT_SETTINGS
    print(json.dumps(asyncio.run(_load_instruments(args.source, path))))
    return 0


def _file(path: str, what: str) -> bytes:
    from app.reconcile.sources import ReconcileError

    try:
        return Path(path).read_bytes()
    except OSError:
        raise ReconcileError(f"The {what} could not be read.") from None


def _is_report(path: Path) -> bool:
    """Only an earlier report may be written over."""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(path, read_only=True)
        try:
            return wb.sheetnames[:2] == ["Result", "Comparison"]
        finally:
            wb.close()
    except Exception:
        return False


def _write(path: str, data: bytes, *, replace: bool, inputs: list[str | None]) -> None:
    """Never over a file that was read, nor over a sheet that may be filled in already."""
    from app.reconcile.sources import ReconcileError

    out = Path(path)
    if out.suffix.lower() != ".xlsx":
        raise ReconcileError("--out must be an .xlsx file.")
    if any(out.resolve() == Path(p).resolve() for p in inputs if p):
        raise ReconcileError("--out is a file this command reads. Choose another name.")
    if out.exists() and not (replace and _is_report(out)):
        raise ReconcileError("The --out file exists already. Choose another name.")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
    except OSError:
        raise ReconcileError("--out could not be written. Is the file open in Excel?") from None


async def _reconcile_actual(args: argparse.Namespace) -> tuple[Actual, list[Issue]]:
    from app.reconcile.sources import ReconcileError, from_database, from_file
    from app.template.spec import load_spec

    settings = get_settings()
    if args.file:
        data = _file(args.file, "template")
        return from_file(data, lambda v: load_spec(settings.template_spec_dir, v), args.date)
    if not settings.database_url:
        raise ReconcileError("Missing settings: IB_DATABASE_URL")
    engine = create_async_engine(settings.database_url, pool_size=1, max_overflow=0)
    try:
        async with session_factory(engine)() as db:
            return await from_database(db, args.client, args.date), []
    finally:
        await engine.dispose()


def _reconcile_sheet_command(args: argparse.Namespace) -> int:
    from app.reconcile.sheets import expected_sheet
    from app.reconcile.sources import ReconcileError

    try:
        actual, _ = asyncio.run(_reconcile_actual(args))
        if not actual.accounts:
            raise ReconcileError("No accounts were found.")
        _write(args.out, expected_sheet(actual), replace=False, inputs=[args.file])
    except ReconcileError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_SETTINGS
    print("The sheet is written. Fill it in with the figures of the old workbook.")
    return 0


def _reconcile_command(args: argparse.Namespace) -> int:
    from app.reconcile.compare import reconcile
    from app.reconcile.sheets import read_expected, report
    from app.reconcile.sources import ReconcileError

    try:
        expected = read_expected(_file(args.expected, "sheet with the expected figures"))
        actual, issues = asyncio.run(_reconcile_actual(args))
        outcome = reconcile(actual, expected)
        data = report(outcome, issues, actual, date.today())
        _write(args.out, data, replace=True, inputs=[args.file, args.expected])
    except ReconcileError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_SETTINGS
    # Counts only: this can be passed on without a name, a code or an amount.
    for group, counts in outcome.counts().items():
        shown = ", ".join(f"{status.value}: {n}" for status, n in counts.items())
        print(f"{group:<12} {shown}")
    if "Holdings" not in outcome.counts():
        print("Holdings     not filled in: single holdings were not compared")
    if issues:
        print(f"Errors in the template that stop its upload: {len(issues)}")
    passed = outcome.passed and not issues
    print("PASSED" if passed else "NOT PASSED")
    print("The Excel report has the client's figures: keep it on this computer.")
    return 0 if passed else EXIT_NOT_RECONCILED


def _create_admin_command(args: argparse.Namespace) -> int:
    outcome = asyncio.run(_create_admin(args.email.strip(), args.name.strip()))
    if outcome == "exists":
        print("An active Admin already exists. Invite users from Admin -> Users.", file=sys.stderr)
        return 1
    if outcome == "taken":
        print("That email belongs to another user. Use a different email.", file=sys.stderr)
        return 1
    if outcome == "inactive":
        print("That Admin is deactivated. Use a different email.", file=sys.stderr)
        return 1
    if outcome == "reset_sent":
        print(
            f"{args.email.strip()} set a password but never finished MFA. A reset link was sent "
            "(valid for 1 hour) to set the password and MFA again."
        )
    else:
        print(f"Invitation sent to {args.email.strip()} (valid for 72 hours).")
    print("With the console email sender (development) the email and its link are printed above.")
    return 0


def _export_openapi_command(args: argparse.Namespace) -> int:
    # Imported here: building the app is only needed for this command.
    from main import create_app

    schema = create_app(get_settings()).openapi()
    out = Path(args.out)
    out.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"OpenAPI schema written to {out}")
    return 0


def _report_samples_command(args: argparse.Namespace) -> int:
    from app.reports.pdf import render_pdf
    from app.reports.sample import sample
    from app.reports.xlsx import render_xlsx

    folder = Path(args.out)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "sample-report.pdf").write_bytes(render_pdf(sample()))
    (folder / "sample-report.xlsx").write_bytes(render_xlsx(sample()))
    print(f"Wrote sample-report.pdf and sample-report.xlsx to {folder}")
    return 0


def _template_blank_command(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from app.template.spec import load_spec
    from app.template.writer import IST, TemplateRequest, template_filename, write_template

    settings = get_settings()
    now = datetime.now(UTC)
    try:
        loaded = load_spec(settings.template_spec_dir, args.version)
        request = TemplateRequest(
            mode="blank", client_code=args.client_code, exported_by="cli", now=now
        )
        content = write_template(loaded, request)
    except ValueError as exc:
        # A wrong --version or --client-code: the message names the input, nothing secret.
        print(str(exc), file=sys.stderr)
        return EXIT_SETTINGS
    out = Path(args.out)
    # A path without .xlsx is a folder, created if needed.
    if out.suffix.lower() != ".xlsx":
        out.mkdir(parents=True, exist_ok=True)
        out = out / template_filename(args.client_code, "blank", now.astimezone(IST).date())
    else:
        out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(content)
    print(f"Blank {loaded.spec.version} template written to {out}")
    return 0


def _template_docs_command(args: argparse.Namespace) -> int:
    from app.template.docs import render_markdown
    from app.template.spec import load_spec

    loaded = load_spec(get_settings().template_spec_dir, args.version)
    out = Path(args.out)
    out.write_text(render_markdown(loaded), encoding="utf-8", newline="\n")
    print(f"Template docs written to {out}")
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
    verify = sub.add_parser("verify-audit", help="Verify the audit log hash chain")
    verify.add_argument(
        "--record",
        action="store_true",
        help="Append an AUDIT_CHAIN_VERIFIED event with the result (nightly job)",
    )
    admin = sub.add_parser(
        "create-admin", help="Invite the first Admin (until an Admin with MFA exists)"
    )
    export = sub.add_parser(
        "export-openapi", help="Write the OpenAPI schema (for the web app's generated client)"
    )
    export.add_argument("--out", required=True, help="Output JSON file")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    blank = sub.add_parser("template-blank", help="Write a blank Excel template")
    blank.add_argument("--out", required=True, help="Output .xlsx file, or a folder")
    blank.add_argument("--client-code", default=None, help="Client ID to pre-fill, e.g. CCL-000001")
    blank.add_argument("--version", default="IB-T1.0", help="Template version")
    samples = sub.add_parser("report-samples", help="Write a made-up PDF and Excel report")
    samples.add_argument("--out", required=True, help="Output folder")
    docs = sub.add_parser("template-docs", help="Write the template spec as Markdown")
    docs.add_argument("--out", required=True, help="Output .md file")
    docs.add_argument("--version", default="IB-T1.0", help="Template version")
    load = sub.add_parser(
        "load-instruments", help="Load the instrument master from a file (reads it from disk)"
    )
    load.add_argument("--source", required=True, choices=SEED_SOURCES)
    load.add_argument("--file", required=True, help="The NSE, BSE or AMFI file you downloaded")
    market = sub.add_parser(
        "load-market-data", help="Load prices, rates, benchmark values or holidays from a file"
    )
    market.add_argument("--source", required=True, choices=RUN_SOURCES)
    market.add_argument("--file", required=True, help="The file you downloaded or filled in")
    market.add_argument("--date", type=date.fromisoformat, help="nse, bse: its day, YYYY-MM-DD")
    sub.add_parser("check-storage", help="Test the Supabase Storage buckets with a small file")
    for name, text in (
        ("reconcile-sheet", "Write the empty sheet for the figures of the old workbook"),
        ("reconcile", "Compare those figures with a filled template or with the database"),
    ):
        rec = sub.add_parser(name, help=text)
        source = rec.add_mutually_exclusive_group(required=True)
        source.add_argument("--file", help="A filled template: nothing is saved, no database")
        source.add_argument("--client", help="Client ID in the database, e.g. CCL-000001")
        rec.add_argument("--date", type=date.fromisoformat, help="Holdings on this day, YYYY-MM-DD")
        rec.add_argument("--out", required=True, help="Output .xlsx file")
        if name == "reconcile":
            rec.add_argument("--expected", required=True, help="The sheet you filled in")
    args, extra = parser.parse_known_args(argv)
    if args.command.startswith("reconcile"):
        # A path or an Excel warning can hold a client's name or an amount: neither is shown.
        warnings.simplefilter("ignore")
        if extra:
            parser.error("unknown arguments (a path with a space needs quotes)")
    elif extra:
        parser.error(f"unrecognized arguments: {' '.join(extra)}")
    commands = {
        "bootstrap-db": _bootstrap_db,
        "verify-audit": _verify_audit_command,
        "create-admin": _create_admin_command,
        "export-openapi": _export_openapi_command,
        "template-blank": _template_blank_command,
        "report-samples": _report_samples_command,
        "template-docs": _template_docs_command,
        "check-storage": _check_storage_command,
        "load-market-data": _load_market_data_command,
        "load-instruments": _load_instruments_command,
        "reconcile-sheet": _reconcile_sheet_command,
        "reconcile": _reconcile_command,
    }
    try:
        return commands[args.command](args)
    except TemplateSpecError as exc:
        # The spec is a file in the repository: its problems are safe to print.
        print(str(exc), file=sys.stderr)
        return EXIT_SETTINGS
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
