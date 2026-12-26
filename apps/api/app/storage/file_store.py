"""File storage behind one interface (PLAN.md §20.4, §21.0 rule 4).

Paths are `<bucket>/<client_code>/<yyyy>/<id>.<ext>` on every platform. There is no delete:
files are retained (minimum 5 years, §25.4).

LocalFileStore keeps files on disk for development and tests. SupabaseStorageFileStore keeps
them in private Supabase Storage buckets (Stage 1). Signed URLs are IntelBook's own for both:
HMAC-signed, they expire, and api/endpoints/files.py serves them, so the browser never talks
to the storage (§21.0 rule 5).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import http.client
import json
import logging
import re
import time
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Protocol
from urllib.parse import quote

from app.core.config import Settings

logger = logging.getLogger("intelbook.files")

FILES_URL = "/api/v1/intelbook/files"
STORAGE_TIMEOUT_SECONDS = 60
BUCKETS = frozenset({"ib-uploads", "ib-reports", "ib-backups"})
_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class FileStoreError(Exception):
    pass


class FileStoreUnavailableError(FileStoreError):
    """The storage did not answer, or refused the request: the file may well be there."""


class FileStore(Protocol):
    async def put(self, path: str, data: bytes, content_type: str) -> str: ...
    async def get(self, path: str) -> bytes: ...
    async def signed_url(
        self, path: str, expires_in: int = 3600, filename: str = ""
    ) -> str: ...  # `filename` is what the browser saves the file as
    def verify_signature(
        self, path: str, expires: int, signature: str, filename: str = ""
    ) -> bool: ...


def validate_path(path: str) -> PurePosixPath:
    """Accept only `<bucket>/<segment>/.../<file>` with safe segments (no traversal)."""
    parts = path.split("/")
    if len(parts) < 2 or parts[0] not in BUCKETS:
        raise FileStoreError(f"Path must start with one of {sorted(BUCKETS)}")
    if any(not _SEGMENT.match(part) or set(part) == {"."} for part in parts):
        raise FileStoreError("Path contains an invalid segment")
    return PurePosixPath(*parts)


class _SignedLinks:
    """Links to IntelBook's own files endpoint: signed, for one file, and only for a time."""

    def __init__(self, url_secret: str, url_base: str) -> None:
        self._secret = url_secret.encode("utf-8")
        self.url_base = url_base

    async def signed_url(self, path: str, expires_in: int = 3600, filename: str = "") -> str:
        validate_path(path)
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


class LocalFileStore(_SignedLinks):
    def __init__(self, root: Path, url_secret: str, url_base: str = "/files") -> None:
        super().__init__(url_secret, url_base)
        self.root = root.resolve()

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


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """The storage does not redirect. Following one would hand the key to another address."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirects)


class SupabaseStorageFileStore(_SignedLinks):
    """Private Supabase Storage buckets, over the Storage HTTPS API. The key stays on the
    backend, and neither it nor a path is ever logged."""

    def __init__(
        self, project_url: str, key: str, url_secret: str, url_base: str = "/files"
    ) -> None:
        super().__init__(url_secret, url_base)
        self.api = f"{project_url.rstrip('/')}/storage/v1"
        self._headers = {"apikey": key, "User-Agent": "intelbook-api"}
        if key.startswith("eyJ"):  # the older service_role key is a JWT and is sent as one too
            self._headers["Authorization"] = f"Bearer {key}"

    async def put(self, path: str, data: bytes, content_type: str) -> str:
        validate_path(path)
        headers = {"Content-Type": content_type, "x-upsert": "false"}
        status, body = await asyncio.to_thread(self._send, "POST", f"object/{path}", data, headers)
        if 200 <= status < 300:
            return path
        if status == 409 or _error(body)[0] == "409":
            raise FileStoreError("File already exists; stored files are never overwritten")
        raise self._refused(status, body)

    async def get(self, path: str) -> bytes:
        validate_path(path)
        where = f"object/authenticated/{path}"
        try:
            status, body = await asyncio.to_thread(self._send, "GET", where)
        except FileStoreUnavailableError:
            # Reading is safe to repeat: one dropped connection must not fail an upload.
            status, body = await asyncio.to_thread(self._send, "GET", where)
        if 200 <= status < 300:
            return body
        code, message = _error(body)
        gone = status == 404 or (status == 400 and code == "404")
        if gone and "bucket" not in message:  # a missing bucket is a wrong set-up
            raise FileStoreError("File not found")
        raise self._refused(status, body)

    async def is_public(self, path: str) -> bool:
        """Whether anyone can read the file without a key (`check-storage`): it must not be so."""
        status, _ = await asyncio.to_thread(
            self._send, "GET", f"object/public/{path}", None, None, False
        )
        if 200 <= status < 300:
            return True
        if status in (400, 401, 403, 404):
            return False
        raise self._refused(status, b"")

    @staticmethod
    def _refused(status: int, body: bytes) -> FileStoreUnavailableError:
        reason = f"storage returned {status}"
        if "bucket not found" in _error(body)[1]:
            reason += " (bucket not found)"
        logger.warning(reason)
        return FileStoreUnavailableError(reason)

    def _send(
        self, method: str, where: str, data: bytes | None = None,
        headers: dict[str, str] | None = None, with_key: bool = True,
    ) -> tuple[int, bytes]:  # fmt: skip
        request = urllib.request.Request(  # noqa: S310 - https, checked by Settings
            f"{self.api}/{where}",
            data=data,
            method=method,
            headers={**(self._headers if with_key else {}), **(headers or {})},
        )
        try:
            with _OPENER.open(request, timeout=STORAGE_TIMEOUT_SECONDS) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.read(4096)
            except (OSError, http.client.HTTPException):
                return exc.code, b""
            finally:
                exc.close()
        except (OSError, http.client.HTTPException) as exc:  # URLError, timeouts, resets, TLS
            logger.warning("storage unreachable (%s)", type(exc).__name__)
            raise FileStoreUnavailableError("storage unreachable") from exc


def _error(body: bytes) -> tuple[str, str]:
    """The status and the message (small letters) inside an error: the storage answers some
    errors with HTTP 400 and the real status in the body."""
    try:
        found = json.loads(body)
    except ValueError:
        return "", ""
    if not isinstance(found, dict):
        return "", ""
    return str(found.get("statusCode", "")), str(found.get("message", "")).lower()


def file_store(settings: Settings) -> FileStore:
    """The store the settings ask for, used by the API and the worker."""
    if settings.file_store == "supabase" and settings.supabase_url and settings.supabase_secret_key:
        return SupabaseStorageFileStore(
            settings.supabase_url, settings.supabase_secret_key, settings.signed_url_secret,
            FILES_URL,
        )  # fmt: skip
    return LocalFileStore(settings.local_file_root, settings.signed_url_secret, FILES_URL)
