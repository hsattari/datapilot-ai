"""Encrypt small secrets (connector credentials) at rest, with a key separate from the MFA one (domain separation).

The key comes from MFA_ENCRYPTION_KEY (Key Vault in production). Losing or changing it makes stored credentials
unreadable: the connector then fails with a clear message and the person re-enters them.
"""
import base64
import hashlib
import json

from cryptography.fernet import Fernet, InvalidToken

from ..config import get_settings


def _fernet(purpose: str) -> Fernet:
    s = get_settings()
    material = (s.mfa_encryption_key or s.jwt_secret).encode()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(f"datapilot-{purpose}|".encode() + material).digest()))


def seal(purpose: str, value: dict) -> str:
    return _fernet(purpose).encrypt(json.dumps(value).encode()).decode()


def unseal(purpose: str, token: str) -> dict | None:
    try:
        return json.loads(_fernet(purpose).decrypt(token.encode()))
    except (InvalidToken, ValueError):
        return None
