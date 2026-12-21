"""WireGuard keys: Curve25519, 32 bytes, base64 (what `wg genkey` / `wg pubkey` print)."""

import base64
import binascii

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey


def generate_private_key() -> str:
    raw = X25519PrivateKey.generate().private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    return base64.b64encode(raw).decode()


def public_key(private_key: str) -> str:
    private = X25519PrivateKey.from_private_bytes(_decode(private_key))
    raw = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return base64.b64encode(raw).decode()


def check_key(value: str, what: str = "key") -> str:
    """The key in canonical form. The message never repeats the value: it may be a private key."""
    try:
        return base64.b64encode(_decode(value)).decode()
    except ValueError:
        raise ValueError(f"The {what} is not a WireGuard key (32 bytes, base64).") from None


def _decode(value: str) -> bytes:
    try:
        raw = base64.b64decode(value.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("not base64") from None
    if len(raw) != 32:
        raise ValueError("not 32 bytes")
    return raw
