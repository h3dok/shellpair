"""
Which remote paths the agent's file tools may only touch with the operator's approval.

Everything a tool reads goes to the model provider, and everything it writes can lock the
operator out or run as code, so these paths always ask. Patterns are `fnmatch` patterns on the
REAL path (symlinks resolved by the caller), where `*` also matches `/`.
"""

import fnmatch

from django.conf import settings

# Secrets: reading them sends them to the model provider.
READ_SENSITIVE = (
    "/etc/shadow*",
    "/etc/gshadow*",
    "/etc/ssl/private/*",
    "/etc/ssh/ssh_host_*_key",
    "*/.ssh/id_*",
    "*/.ssh/*_key",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*/.env",
    "*/.env.*",
    "*/.netrc",
    "*/.pgpass",
    "*/.git-credentials",
    "*/.aws/credentials",
    "*/.docker/config.json",
    "*/.kube/config",
)

# Changing them can cut off access, grant it, or run code at boot.
WRITE_SENSITIVE = READ_SENSITIVE + (
    "/etc/ssh/*",
    "/etc/sudoers",
    "/etc/sudoers.d/*",
    "/etc/passwd*",
    "/etc/group*",
    "/etc/pam.d/*",
    "/etc/security/*",
    "/etc/fstab",
    "/etc/crontab",
    "/etc/cron.*/*",
    "/etc/systemd/*",
    "/lib/systemd/*",
    "/usr/lib/systemd/*",
    "/etc/rc.local",
    "/etc/profile",
    "/etc/profile.d/*",
    "/etc/ld.so.*",
    "/boot/*",
    "*/.ssh/*",
    "/etc/network/*",
    "/etc/netplan/*",
)


def _extra() -> tuple[str, ...]:
    return tuple(p for p in (s.strip() for s in settings.SHELLPAIR_SENSITIVE_PATHS) if p)


def _matches(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


def read_needs_approval(real_path: str) -> bool:
    if real_path.endswith(".pub"):
        return False  # public keys are not secret
    return _matches(real_path, READ_SENSITIVE + _extra())


def write_needs_approval(real_path: str) -> bool:
    return _matches(real_path, WRITE_SENSITIVE + _extra())
