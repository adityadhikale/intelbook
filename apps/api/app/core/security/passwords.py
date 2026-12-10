"""Password policy and bcrypt hashing (PLAN.md §5.1).

Policy: 12 to 128 characters, not a common password (NCSC list), not built on a common
password with digits or symbols around it, not the user's email name, not one repeated
character.

Hashing: bcrypt cost 12 over base64(SHA-256(password)). bcrypt reads only the first 72
bytes; pre-hashing makes every character count and keeps the input free of NUL bytes.
bcrypt is slow on purpose, so hashing runs in a worker thread.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
from functools import lru_cache
from pathlib import Path

import bcrypt

MIN_LENGTH = 12
MAX_LENGTH = 128
BCRYPT_COST = 12
COMMON_LIST = Path(__file__).resolve().parents[1] / "data" / "common_passwords.sha256"
_EDGES = re.compile(r"^[\W\d_]+|[\W\d_]+$")


class PasswordPolicyError(ValueError):
    pass


@lru_cache(maxsize=1)
def _common_hashes() -> frozenset[str]:
    lines = COMMON_LIST.read_text(encoding="utf-8").splitlines()
    return frozenset(line for line in lines if line and not line.startswith("#"))


def _listed(word: str) -> bool:
    digest = hashlib.sha256(word.encode("utf-8")).hexdigest()[:16]
    return digest in _common_hashes()


def check_password_policy(password: str, email: str | None = None) -> None:
    """Raise PasswordPolicyError with a readable reason if the password is not allowed."""
    if len(password) < MIN_LENGTH:
        raise PasswordPolicyError(f"Use at least {MIN_LENGTH} characters.")
    if len(password) > MAX_LENGTH:
        raise PasswordPolicyError(f"Use at most {MAX_LENGTH} characters.")
    if "\x00" in password:
        raise PasswordPolicyError("The password contains a character that is not allowed.")
    lowered = password.lower()
    if len(set(lowered)) == 1:
        raise PasswordPolicyError("Do not repeat a single character.")
    base = _EDGES.sub("", lowered)
    if _listed(lowered) or (len(base) >= 4 and _listed(base)):
        raise PasswordPolicyError("This password is too common. Choose a less predictable one.")
    if email:
        name = email.split("@", 1)[0].lower()
        if len(name) >= 4 and name in lowered:
            raise PasswordPolicyError("Do not use your email name in the password.")


def _prehash(password: str) -> bytes:
    return base64.b64encode(hashlib.sha256(password.encode("utf-8")).digest())


def _hash_sync(password: str) -> str:
    return bcrypt.hashpw(_prehash(password), bcrypt.gensalt(BCRYPT_COST)).decode("ascii")


def _verify_sync(password: str, stored: str) -> bool:
    try:
        return bcrypt.checkpw(_prehash(password), stored.encode("ascii"))
    except ValueError:
        return False


# A real hash to check against when the user does not exist, so timing reveals nothing.
_DUMMY_HASH = _hash_sync("dummy-password-for-timing-only")


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hash_sync, password)


async def verify_password(password: str, stored: str | None) -> bool:
    """Constant-effort check: a missing hash still costs one bcrypt verification."""
    if stored is None:
        await asyncio.to_thread(_verify_sync, password, _DUMMY_HASH)
        return False
    return await asyncio.to_thread(_verify_sync, password, stored)
