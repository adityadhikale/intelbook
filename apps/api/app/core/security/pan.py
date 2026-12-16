"""PAN handling (PLAN.md §22.4, §9.3 Holders sheet).

The full PAN is stored only encrypted (AES-256-GCM, bound to the holder), with its last four
characters in plain text for display and an HMAC-SHA256 under a separate key, so the same PAN
entered twice is found without decrypting anything. Nothing here logs a PAN.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import uuid
from dataclasses import dataclass

from app.core.security.crypto import CryptoError, FieldCipher

PAN_PATTERN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")

# The PAN's 4th character says what kind of holder it belongs to (§9.3, W-121).
PAN_TYPE_LETTER = {
    "individual": "P",
    "huf": "H",
    "company": "C",
    "trust": "T",
    "llp": "F",
    "partnership": "F",
}


def normalise_pan(value: str) -> str | None:
    """Upper case without spaces, or None when it is not a PAN (AAAAA9999A)."""
    pan = re.sub(r"\s+", "", value).upper()
    return pan if PAN_PATTERN.match(pan) else None


def pan_matches_type(pan: str, holder_type: str) -> bool:
    expected = PAN_TYPE_LETTER.get(holder_type)
    return expected is None or pan[3] == expected


def mask(last_four: str | None) -> str | None:
    return f"XXXXXX{last_four}" if last_four else None


@dataclass(frozen=True)
class SealedPan:
    encrypted: bytes
    last_four: str
    digest: bytes


def _hash_key(encoded: str) -> bytes:
    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CryptoError("IB_PAN_HASH_KEY is not valid base64") from exc
    if len(key) != 32:
        raise CryptoError("IB_PAN_HASH_KEY must be 32 bytes")
    return key


class PanGuard:
    def __init__(self, cipher: FieldCipher, hash_key: str):
        self._cipher = cipher
        self._hash_key = _hash_key(hash_key)

    def digest(self, pan: str) -> bytes:
        return hmac.new(self._hash_key, pan.encode("ascii"), hashlib.sha256).digest()

    def seal(self, pan: str, holder_id: uuid.UUID) -> SealedPan:
        return SealedPan(
            encrypted=self._cipher.encrypt(pan, _purpose(holder_id)),
            last_four=pan[-4:],
            digest=self.digest(pan),
        )

    def open(self, encrypted: bytes, holder_id: uuid.UUID) -> str:
        return self._cipher.decrypt(encrypted, _purpose(holder_id))


def _purpose(holder_id: uuid.UUID) -> str:
    # Bound to the holder: a value copied onto another holder fails to decrypt.
    return f"pan:{holder_id}"
