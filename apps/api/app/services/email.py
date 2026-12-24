"""Email behind one interface (PLAN.md §21.0 rule 4).

Development uses ConsoleEmailSender, which prints each email to the terminal. Stage 1 sends
through Resend (ResendEmailSender); Stage 2 adds Azure Communication Services, without
changing callers.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import logging
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Protocol, TextIO

from app.core.config import Settings

logger = logging.getLogger("intelbook.email")

RESEND_URL = "https://api.resend.com/emails"
RESEND_TIMEOUT_SECONDS = 15


class EmailSendError(Exception):
    """The provider did not accept the email."""


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    text: str
    html: str | None = None


class EmailSender(Protocol):
    async def send(self, message: EmailMessage) -> None: ...


class ConsoleEmailSender:
    """Writes emails to the terminal. Development and tests only."""

    def __init__(self, sender: str, stream: TextIO | None = None) -> None:
        self.sender = sender
        self.stream = stream
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)
        stream = self.stream or sys.stdout
        rule = "-" * 72
        stream.write(
            f"\n{rule}\nEMAIL (console, not sent)\nFrom: {self.sender}\nTo: {message.to}\n"
            f"Subject: {message.subject}\n\n{message.text}\n{rule}\n"
        )
        stream.flush()


class ResendEmailSender:
    """Sends through the Resend HTTPS API (PLAN.md §21.0, Stage 1). The API key stays on the
    backend; email bodies hold one-time links, so they are never logged."""

    def __init__(self, sender: str, api_key: str, url: str = RESEND_URL) -> None:
        self.sender = sender
        self.api_key = api_key
        self.url = url

    async def send(self, message: EmailMessage) -> None:
        payload: dict[str, object] = {
            "from": self.sender,
            "to": [message.to],
            "subject": message.subject,
            "text": message.text,
        }
        if message.html:
            payload["html"] = message.html
        await asyncio.to_thread(self._post, json.dumps(payload).encode("utf-8"))

    def _post(self, body: bytes) -> None:
        request = urllib.request.Request(  # noqa: S310 - fixed https URL
            self.url,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "intelbook-api",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=RESEND_TIMEOUT_SECONDS) as response:  # noqa: S310
                status = response.status
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
        except (OSError, http.client.HTTPException) as exc:  # URLError, timeouts, resets, TLS
            logger.warning("email not sent: provider unreachable (%s)", type(exc).__name__)
            raise EmailSendError("provider unreachable") from exc
        if not 200 <= status < 300:
            logger.warning("email not sent: provider returned %s", status)
            raise EmailSendError(f"provider returned {status}")


def email_sender(settings: Settings) -> EmailSender:
    """The sender the settings ask for, used by the API and the worker."""
    if settings.email_sender == "resend" and settings.resend_api_key:  # key checked by Settings
        return ResendEmailSender(settings.email_from, settings.resend_api_key)
    return ConsoleEmailSender(settings.email_from)
