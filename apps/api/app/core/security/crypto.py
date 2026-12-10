"""Field-level encryption with AES-256-GCM (PLAN.md §22.4).

Stored value: key_version (1 byte) || nonce (12 bytes) || ciphertext || tag (16 bytes).
Each value is bound to its purpose (e.g. "mfa:<user id>") as associated data, so a value
copied to another row or field fails to decrypt. Encryption happens only in the backend.
"""

from __future__ import annotations

import base64
import binascii
import os
from collections.abc import Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

NONCE_BYTES = 12


class CryptoError(Exception):
    pass


def _key(encoded: str) -> bytes:
    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CryptoError("Field encryption key is not valid base64") from exc
    if len(key) != 32:
        raise CryptoError("Field encryption key must be 32 bytes")
    return key


class FieldCipher:
    def __init__(self, current_key: str, current_version: int, old_keys: Mapping[int, str]):
        if not 1 <= current_version <= 255:
            raise CryptoError("Field key version must be 1-255")
        self._version = current_version
        self._keys = {int(v): _key(k) for v, k in old_keys.items()}
        self._keys[current_version] = _key(current_key)

    def encrypt(self, plaintext: str, purpose: str) -> bytes:
        nonce = os.urandom(NONCE_BYTES)
        sealed = AESGCM(self._keys[self._version]).encrypt(
            nonce, plaintext.encode("utf-8"), purpose.encode("utf-8")
        )
        return bytes([self._version]) + nonce + sealed

    def decrypt(self, blob: bytes, purpose: str) -> str:
        if len(blob) < 1 + NONCE_BYTES + 16:
            raise CryptoError("Encrypted value is too short")
        key = self._keys.get(blob[0])
        if key is None:
            raise CryptoError("Encrypted with an unknown key version")
        nonce, sealed = blob[1 : 1 + NONCE_BYTES], blob[1 + NONCE_BYTES :]
        try:
            return AESGCM(key).decrypt(nonce, sealed, purpose.encode("utf-8")).decode("utf-8")
        except InvalidTag as exc:
            raise CryptoError("Encrypted value failed its integrity check") from exc
