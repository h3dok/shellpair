"""Encryption at rest for host credentials (Fernet, key from SHELLPAIR_CREDENTIALS_KEY)."""

from functools import cache

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


@cache
def _fernet() -> Fernet:
    key = settings.SHELLPAIR_CREDENTIALS_KEY
    if not key:
        raise ImproperlyConfigured("SHELLPAIR_CREDENTIALS_KEY is not set; see .env.example")
    return Fernet(key)


def encrypt(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()
