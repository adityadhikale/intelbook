"""Email behind one interface (PLAN.md §21.0 rule 4).

Development uses ConsoleEmailSender, which prints each email to the terminal. Stage 1 adds a
transactional provider and Stage 2 Azure Communication Services, without changing callers.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Protocol, TextIO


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
