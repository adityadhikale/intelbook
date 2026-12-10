"""No-AI-attribution check (PLAN.md §0.3 and §22.9).

Fails when repository files, commit messages, pull-request text or generated files
(template, reports) contain an AI attribution string. Standard library only, so it runs
anywhere Python 3.12+ is available.

Patterns are stored base64-encoded in patterns.json so this tool's own files never contain
the strings they look for. allowlist.json lists exact lines (by SHA-256 of the stripped line)
that may match, such as the plan's own statement of the rule.

Usage:
    python tools/no_ai_check/check.py files [PATH ...]   # default: all files git knows about
    python tools/no_ai_check/check.py commits RANGE      # e.g. origin/main..HEAD
    python tools/no_ai_check/check.py message FILE       # commit-msg hook
    python tools/no_ai_check/check.py text               # text on stdin (PR title and body)
    python tools/no_ai_check/check.py artifacts PATH ... # generated .xlsx / .docx / .pdf
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
MAX_TEXT_BYTES = 5 * 1024 * 1024
REQUIRED_AUTHOR = "Crest"

# OOXML parts whose text must be checked (properties, strings, sheets, document body).
OOXML_TEXT_PARTS = re.compile(
    r"^(docProps/.*\.xml|xl/sharedStrings\.xml|xl/worksheets/.*\.xml|xl/workbook\.xml"
    r"|xl/comments.*\.xml|word/.*\.xml)$"
)
CORE_CREATOR = re.compile(r"<dc:creator>(.*?)</dc:creator>", re.DOTALL)
CORE_MODIFIER = re.compile(r"<cp:lastModifiedBy>(.*?)</cp:lastModifiedBy>", re.DOTALL)


@dataclass(frozen=True)
class Finding:
    source: str
    line: int
    text: str

    def __str__(self) -> str:
        return f"{self.source}:{self.line}: {self.text.strip()[:200]}"


def load_patterns(path: Path = HERE / "patterns.json") -> list[re.Pattern[str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [
        re.compile(base64.b64decode(item).decode("utf-8"), re.IGNORECASE)
        for item in data["patterns"]
    ]


def line_hash(line: str) -> str:
    return hashlib.sha256(line.strip().encode("utf-8")).hexdigest()


def load_allowlist(path: Path = HERE / "allowlist.json") -> set[tuple[str, str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {(entry["path"], entry["line_sha256"]) for entry in data["entries"]}


class Scanner:
    def __init__(
        self,
        patterns: list[re.Pattern[str]] | None = None,
        allowlist: set[tuple[str, str]] | None = None,
    ) -> None:
        self.patterns = load_patterns() if patterns is None else patterns
        self.allowlist = load_allowlist() if allowlist is None else allowlist

    def matches(self, text: str) -> bool:
        return any(p.search(text) for p in self.patterns)

    def scan_text(self, text: str, source: str) -> list[Finding]:
        findings = []
        for number, line in enumerate(text.splitlines(), start=1):
            if self.matches(line) and (source, line_hash(line)) not in self.allowlist:
                findings.append(Finding(source, number, line))
        return findings

    def scan_file(self, path: Path, display: str) -> list[Finding]:
        suffix = path.suffix.lower()
        if suffix in {".xlsx", ".xlsm", ".docx"}:
            return self.scan_ooxml(path, display)
        if suffix == ".pdf":
            return self.scan_pdf(path, display)
        try:
            if path.stat().st_size > MAX_TEXT_BYTES:
                return []
            raw = path.read_bytes()
        except OSError:
            return []
        if b"\x00" in raw[:8192]:
            return []  # binary
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return []
        return self.scan_text(text, display)

    def scan_ooxml(self, path: Path, display: str) -> list[Finding]:
        findings: list[Finding] = []
        try:
            archive = zipfile.ZipFile(path)
        except zipfile.BadZipFile:
            return [Finding(display, 0, "not a valid Office file")]
        with archive:
            for name in archive.namelist():
                if not OOXML_TEXT_PARTS.match(name):
                    continue
                text = archive.read(name).decode("utf-8", errors="replace")
                # XML is often one long line; split tags so findings point somewhere useful.
                text = text.replace("><", ">\n<")
                findings.extend(self.scan_text(text, f"{display}!{name}"))
                if name == "docProps/core.xml":
                    findings.extend(self._check_author(text, f"{display}!{name}"))
        return findings

    @staticmethod
    def _check_author(core_xml: str, source: str) -> list[Finding]:
        findings = []
        for label, pattern in (("creator", CORE_CREATOR), ("lastModifiedBy", CORE_MODIFIER)):
            match = pattern.search(core_xml)
            if match and match.group(1).strip() != REQUIRED_AUTHOR:
                findings.append(
                    Finding(source, 0, f"{label} is '{match.group(1).strip()}', expected Crest")
                )
        return findings

    def scan_pdf(self, path: Path, display: str) -> list[Finding]:
        # Document information and XMP metadata are stored as plain text in the file.
        text = path.read_bytes().decode("latin-1")
        return self.scan_text(text, display)


def git(*args: str) -> str:
    result = subprocess.run(  # noqa: S603 - fixed git arguments, no shell
        ["git", *args],  # noqa: S607
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return result.stdout


def repo_files() -> list[str]:
    output = git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return [name for name in output.split("\0") if name]


def cmd_files(scanner: Scanner, paths: list[str]) -> list[Finding]:
    names = paths or repo_files()
    findings: list[Finding] = []
    for name in names:
        path = (REPO_ROOT / name).resolve()
        if path.is_file():
            display = (
                path.relative_to(REPO_ROOT).as_posix() if path.is_relative_to(REPO_ROOT) else name
            )
            findings.extend(scanner.scan_file(path, display))
    return findings


def cmd_commits(scanner: Scanner, rev_range: str) -> list[Finding]:
    output = git("log", "--format=%H%x00%an%x00%ae%x00%B%x1e", rev_range)
    findings: list[Finding] = []
    for record in output.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        sha, author, email, body = record.split("\0", 3)
        source = f"commit {sha[:10]}"
        findings.extend(scanner.scan_text(f"{author} <{email}>\n{body}", source))
    return findings


def cmd_message(scanner: Scanner, message_file: str) -> list[Finding]:
    text = Path(message_file).read_text(encoding="utf-8")
    # Git comment lines (status summary) are not part of the message.
    kept = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
    return scanner.scan_text(kept, "commit message")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="No-AI-attribution check")
    sub = parser.add_subparsers(dest="command", required=True)
    files = sub.add_parser("files")
    files.add_argument("paths", nargs="*")
    commits = sub.add_parser("commits")
    commits.add_argument("range")
    message = sub.add_parser("message")
    message.add_argument("file")
    sub.add_parser("text")
    artifacts = sub.add_parser("artifacts")
    artifacts.add_argument("paths", nargs="+")
    args = parser.parse_args(argv)

    scanner = Scanner()
    if args.command == "files":
        findings = cmd_files(scanner, args.paths)
    elif args.command == "commits":
        findings = cmd_commits(scanner, args.range)
    elif args.command == "message":
        findings = cmd_message(scanner, args.file)
    elif args.command == "text":
        findings = scanner.scan_text(sys.stdin.read(), "text")
    else:
        findings = []
        for name in args.paths:
            findings.extend(scanner.scan_file(Path(name), name))

    if findings:
        print("No-AI-attribution check FAILED. Remove these (PLAN.md §22.9):", file=sys.stderr)
        for finding in findings:
            print(f"  {finding}", file=sys.stderr)
        return 1
    print(f"No-AI-attribution check passed ({args.command}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
