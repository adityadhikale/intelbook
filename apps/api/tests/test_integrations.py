"""ConsoleEmailSender and LocalFileStore."""

import io
import time
from pathlib import Path

import pytest

from app.services.email import ConsoleEmailSender, EmailMessage
from app.storage.file_store import FileStoreError, LocalFileStore, validate_path


async def test_console_email_prints_and_records() -> None:
    stream = io.StringIO()
    sender = ConsoleEmailSender("IntelBook <no-reply@localhost>", stream=stream)
    message = EmailMessage(
        to="new.user@crest.test", subject="You are invited", text="Open the link"
    )
    await sender.send(message)
    output = stream.getvalue()
    assert "To: new.user@crest.test" in output
    assert "Subject: You are invited" in output
    assert "not sent" in output
    assert sender.sent == [message]


@pytest.fixture
def store(tmp_path: Path) -> LocalFileStore:
    return LocalFileStore(tmp_path / "files", url_secret="test-secret")


async def test_put_and_get_round_trip(store: LocalFileStore) -> None:
    path = "ib-uploads/CCL-000001/2026/abc.xlsx"
    assert await store.put(path, b"data", "application/octet-stream") == path
    assert await store.get(path) == b"data"


async def test_files_are_never_overwritten(store: LocalFileStore) -> None:
    path = "ib-reports/CCL-000001/2026/r1.pdf"
    await store.put(path, b"one", "application/pdf")
    with pytest.raises(FileStoreError, match="never overwritten"):
        await store.put(path, b"two", "application/pdf")
    assert await store.get(path) == b"one"


@pytest.mark.parametrize(
    "path",
    [
        "ib-uploads/../../etc/passwd",
        "ib-uploads/CCL-000001/../x.xlsx",
        "other-bucket/CCL-000001/x.xlsx",
        "ib-uploads",
        "ib-uploads/CR 0001/x.xlsx",
        "ib-uploads//x.xlsx",
        "/ib-uploads/x.xlsx",
        "ib-uploads\\x.xlsx",
    ],
)
def test_unsafe_paths_are_rejected(path: str) -> None:
    with pytest.raises(FileStoreError):
        validate_path(path)


async def test_missing_file(store: LocalFileStore) -> None:
    with pytest.raises(FileStoreError, match="not found"):
        await store.get("ib-uploads/CCL-000001/2026/none.xlsx")


async def test_signed_url_verifies_and_expires(store: LocalFileStore) -> None:
    path = "ib-reports/CCL-000001/2026/r1.pdf"
    url = await store.signed_url(path, expires_in=60)
    query = dict(part.split("=") for part in url.split("?")[1].split("&"))
    expires, sig = int(query["expires"]), query["sig"]
    assert store.verify_signature(path, expires, sig)
    assert not store.verify_signature("ib-reports/CCL-000002/2026/r1.pdf", expires, sig)
    assert not store.verify_signature(path, expires, "0" * 64)
    assert not store.verify_signature(path, int(time.time()) - 1, sig)


def test_file_store_has_no_delete(store: LocalFileStore) -> None:
    assert not any(name.startswith(("delete", "remove")) for name in dir(store))
