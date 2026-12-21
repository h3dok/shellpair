"""
Is a host there right now: a TCP connection to its SSH port, opened and closed. Nothing is sent
and nobody logs in, so it says that the port answers, not that the login works.
"""

import asyncio
from collections.abc import Iterable

from django.utils import timezone

from .models import Host

TIMEOUT = 1.0  # seconds; all hosts are tried at once, so the whole probe takes no longer


async def _answers(hostname: str, port: int) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(hostname, port), TIMEOUT)
    except (OSError, TimeoutError, ValueError):  # refused, unreachable, no such name, bad name
        return False
    writer.close()
    return True


async def online(hosts: Iterable[Host]) -> dict[int, bool | None]:
    """
    Host id -> its SSH port answers. `None` for a host behind a jump host: it is reachable only
    through an SSH connection to that host, which a probe does not open. A host that answered
    gets `last_seen` set, in the database and on the object given.
    """
    hosts = list(hosts)
    direct = [h for h in hosts if h.jump_host_id is None]
    answers = await asyncio.gather(*(_answers(h.hostname, h.port) for h in direct))
    seen = [h for h, ok in zip(direct, answers, strict=True) if ok]
    if seen:
        now = timezone.now()
        await Host.objects.filter(pk__in=[h.id for h in seen]).aupdate(last_seen=now)
        for h in seen:
            h.last_seen = now
    return {h.id: None for h in hosts} | {
        h.id: ok for h, ok in zip(direct, answers, strict=True)
    }


def report(hosts: Iterable[Host], status: dict[int, bool | None]) -> dict[int, dict]:
    """The probe's answer per host, as the API and the agent get it."""
    return {
        h.id: {
            "online": status[h.id],
            "last_seen": h.last_seen.isoformat() if h.last_seen else None,
        }
        for h in hosts
    }
