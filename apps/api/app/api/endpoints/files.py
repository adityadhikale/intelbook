"""Serves the signed links of the local file store (PLAN.md §20.4). Cloud stores serve their own.

The link is the permission: it is signed, names one file, and stops working after its time.
Only reports are served this way.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response

from app.api.deps import public
from app.core.errors import AppError
from app.storage.file_store import FileStoreError, LocalFileStore

router = APIRouter(prefix="/files", tags=["files"])

MEDIA = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


@router.get(
    "/{path:path}",
    dependencies=[public()],
    response_class=Response,
    responses={200: {"content": {m: {} for m in MEDIA.values()}, "description": "The file."}},
)
async def signed_file(
    path: str,
    request: Request,
    expires: int,
    sig: Annotated[str, Query(max_length=128)],
    name: Annotated[str, Query(max_length=200)] = "",
) -> Response:
    store = request.app.state.file_store
    refused = AppError(403, "This link is not valid or has expired. Ask for a new one.")
    if not isinstance(store, LocalFileStore) or not path.startswith("ib-reports/"):
        raise refused
    if not store.verify_signature(path, expires, sig, name):
        raise refused
    media = MEDIA.get(path.rsplit(".", 1)[-1])
    if media is None:
        raise refused
    try:
        content = await store.get(path)
    except FileStoreError:
        raise AppError(404, "The file was not found.") from None
    safe = "".join(c for c in name if c.isascii() and (c.isalnum() or c in "._-")) or "report"
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{safe}"',
            "Cache-Control": "no-store",
        },
    )
