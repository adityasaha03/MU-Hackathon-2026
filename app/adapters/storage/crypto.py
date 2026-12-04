"""AES-256-GCM authenticated encryption helper for restricted_payloads (B02 / E05-B)."""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.adapters.storage.postgres import _read_dotenv_values


class CryptoError(RuntimeError):
    """Fail-closed encryption/decryption error (never leaks key or plaintext)."""


@dataclass(frozen=True, slots=True)
class EncryptedBlob:
    """AES-256-GCM encrypted payload bundle stored in PostgreSQL."""

    ciphertext: bytes
    nonce: bytes
    key_id: str


def build_aad(
    *,
    entity_type: str,
    entity_id: str,
    field_name: str,
    schema_version: int,
    key_id: str,
) -> bytes:
    """Build canonical AAD binding ciphertext to its exact DB record, field, schema, and key."""
    payload = {
        "entity_type": entity_type,
        "entity_id": entity_id,
        "field_name": field_name,
        "schema_version": schema_version,
        "key_id": key_id,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def load_encryption_key(env_path: Path | None = None) -> bytes:
    """Load 32-byte AES-256 key from APP_ENCRYPTION_KEY or FIELD_ENCRYPTION_KEY_B64."""
    dotenv = _read_dotenv_values(env_path)
    raw = (
        os.environ.get("APP_ENCRYPTION_KEY")
        or os.environ.get("FIELD_ENCRYPTION_KEY_B64")
        or dotenv.get("APP_ENCRYPTION_KEY")
        or dotenv.get("FIELD_ENCRYPTION_KEY_B64")
    )
    if not raw:
        raise CryptoError("Missing encryption key (APP_ENCRYPTION_KEY / FIELD_ENCRYPTION_KEY_B64).")
    try:
        decoded = base64.b64decode(raw.strip(), validate=True)
    except Exception as exc:
        raise CryptoError("Invalid base64 encryption key format.") from exc
    if len(decoded) != 32:
        raise CryptoError("Encryption key must decode to exactly 32 bytes for AES-256-GCM.")
    return decoded


class FieldEncryptor:
    """AES-256-GCM field encryptor with fresh 12-byte nonces and canonical AAD."""

    def __init__(
        self,
        key_bytes: bytes | None = None,
        *,
        key_id: str = "primary-v1",
        env_path: Path | None = None,
    ) -> None:
        resolved_key = key_bytes if key_bytes is not None else load_encryption_key(env_path)
        if len(resolved_key) != 32:
            raise CryptoError("AES-256-GCM requires a 32-byte key.")
        if not key_id:
            raise CryptoError("key_id must be non-empty.")
        self._key = resolved_key
        self._key_id = key_id
        self._aesgcm = AESGCM(resolved_key)

    @property
    def key_id(self) -> str:
        return self._key_id

    def encrypt(
        self,
        plaintext: str | bytes,
        *,
        entity_type: str,
        entity_id: str,
        field_name: str,
        schema_version: int = 1,
    ) -> EncryptedBlob:
        """Encrypt plaintext bytes/str with a fresh 12-byte random nonce and AAD."""
        if schema_version <= 0:
            raise CryptoError("schema_version must be positive.")
        raw = plaintext.encode("utf-8") if isinstance(plaintext, str) else plaintext
        nonce = os.urandom(12)
        aad = build_aad(
            entity_type=entity_type,
            entity_id=entity_id,
            field_name=field_name,
            schema_version=schema_version,
            key_id=self._key_id,
        )
        ciphertext = self._aesgcm.encrypt(nonce, raw, aad)
        return EncryptedBlob(ciphertext=ciphertext, nonce=nonce, key_id=self._key_id)

    def decrypt(
        self,
        blob: EncryptedBlob,
        *,
        entity_type: str,
        entity_id: str,
        field_name: str,
        schema_version: int = 1,
    ) -> bytes:
        """Authenticate and decrypt ciphertext; fails closed on wrong key, AAD, or tamper."""
        if len(blob.nonce) != 12:
            raise CryptoError("Invalid GCM nonce length (expected 12 bytes).")
        if blob.key_id != self._key_id:
            raise CryptoError("Encryption key_id mismatch.")
        aad = build_aad(
            entity_type=entity_type,
            entity_id=entity_id,
            field_name=field_name,
            schema_version=schema_version,
            key_id=blob.key_id,
        )
        try:
            return self._aesgcm.decrypt(blob.nonce, blob.ciphertext, aad)
        except InvalidTag as exc:
            raise CryptoError("AES-256-GCM authentication failed.") from exc

    def decrypt_text(
        self,
        blob: EncryptedBlob,
        *,
        entity_type: str,
        entity_id: str,
        field_name: str,
        schema_version: int = 1,
    ) -> str:
        """Decrypt UTF-8 restricted text payload."""
        raw = self.decrypt(
            blob,
            entity_type=entity_type,
            entity_id=entity_id,
            field_name=field_name,
            schema_version=schema_version,
        )
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CryptoError("Decrypted payload is not valid UTF-8.") from exc
