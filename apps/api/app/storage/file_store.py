"""File storage behind one interface (PLAN.md §20.4, §21.0 rule 4).

Paths are `<bucket>/<client_code>/<yyyy>/<id>.<ext>` on every platform. There is no delete:
files are retained (minimum 5 years, §25.4).

LocalFileStore keeps files on disk for development and tests. Its signed URLs are HMAC-signed
and expire; api/endpoints/files.py serves them.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import time
from pathlib import Path, PurePosixPath
from typing import Protocol
from urllib.parse import quote

BUCKETS = frozenset({"ib-uploads", "ib-reports", "ib-backups"})
_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class FileStoreError(Exception):
    pass


class FileStore(Protocol):
    async def put(self, path: str, data: bytes, content_type: str) -> str: ...
    async def get(self, path: str) -> bytes: ...
    async def signed_url(
        self, path: str, expires_in: int = 3600, filename: str = ""
    ) -> str: ...  # `filename` is what the browser saves the file as


def validate_path(path: str) -> PurePosixPath:
    """Accept only `<bucket>/<segment>/.../<file>` with safe segments (no traversal)."""
    parts = path.split("/")
    if len(parts) < 2 or parts[0] not in BUCKETS:
        raise FileStoreError(f"Path must start with one of {sorted(BUCKETS)}")
    if any(not _SEGMENT.match(part) or set(part) == {"."} for part in parts):
        raise FileStoreError("Path contains an invalid segment")
    return PurePosixPath(*parts)


class LocalFileStore:
    def __init__(self, root: Path, url_secret: str, url_base: str = "/files") -> None:
        self.root = root.resolve()
        self._secret = url_secret.encode("utf-8")
        self.url_base = url_base

    def _full_path(self, path: str) -> Path:
        full = (self.root / validate_path(path)).resolve()
        if not full.is_relative_to(self.root):
            raise FileStoreError("Path escapes the file store root")
        return full

    async def put(self, path: str, data: bytes, content_type: str) -> str:
        full = self._full_path(path)
        if full.exists():
            raise FileStoreError("File already exists; stored files are never overwritten")
        await asyncio.to_thread(self._write, full, data)
        return path

    @staticmethod
    def _write(full: Path, data: bytes) -> None:
        full.parent.mkdir(parents=True, exist_ok=True)
        with full.open("xb") as handle:
            handle.write(data)

    async def get(self, path: str) -> bytes:
        full = self._full_path(path)
        if not full.is_file():
            raise FileStoreError("File not found")
        return await asyncio.to_thread(full.read_bytes)

    async def signed_url(self, path: str, expires_in: int = 3600, filename: str = "") -> str:
        self._full_path(path)
        expires = int(time.time()) + expires_in
        url = f"{self.url_base}/{quote(path)}?expires={expires}"
        url += f"&sig={self._sign(path, expires, filename)}"
        return f"{url}&name={quote(filename)}" if filename else url

    def verify_signature(self, path: str, expires: int, signature: str, filename: str = "") -> bool:
        if expires < int(time.time()):
            return False
        return hmac.compare_digest(
            self._sign(path, expires, filename).encode(), signature.encode("utf-8", "replace")
        )

    def _sign(self, path: str, expires: int, filename: str) -> str:
        message = f"{path}\n{expires}\n{filename}".encode("utf-8", "replace")
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()
