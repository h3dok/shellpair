"""
The load of a host, shown in the corner of its terminals. One small loop per SSH connection runs on
the host in a channel of its own (never in the operator's shell) and prints a line of `/proc`
numbers every few seconds. A host without `/proc` prints nothing, so nothing is shown.
"""

from collections.abc import AsyncIterator

import asyncssh

# Shell builtins only, except `sleep`. The second line comes after a second, as the CPU needs two.
# When the channel is closed the next `echo` fails, which ends the loop.
_LOOP = (
    "s=1; while read -r c </proc/stat && read -r l </proc/loadavg; do "
    "while read -r k v _; do case $k in MemTotal:) t=$v;; MemAvailable:) a=$v;; esac; "
    'done </proc/meminfo; echo "$c|$l|$t|$a" || exit; sleep $s || exit; s=5; done'
)
COMMAND = f"exec sh -c '{_LOOP}'"  # the login shell may be fish or csh


def parse(line: str) -> tuple[int, int, int, float]:
    """`(cpu ticks, idle ticks, memory used in %, load average of a minute)` of one line."""
    cpu, load, total, available = line.split("|")
    # user nice system idle iowait irq softirq steal; the guest times after them are in `user`.
    ticks = [int(n) for n in cpu.split()[1:9]]
    memory = round(100 * (1 - int(available) / int(total)))
    return sum(ticks), sum(ticks[3:5]), memory, float(load.split()[0])


async def samples(conn: asyncssh.SSHClientConnection) -> AsyncIterator[dict]:
    """`{"cpu": 12, "memory": 41, "load": 0.8}` every few seconds, until the host stops sending."""
    process = await conn.create_process(COMMAND, stderr=asyncssh.DEVNULL)
    try:
        before: tuple[int, int] | None = None
        while line := await process.stdout.readline():
            ticks, idle, memory, load = parse(line)
            if before is not None and ticks > before[0]:
                busy = 1 - (idle - before[1]) / (ticks - before[0])
                cpu = round(100 * min(max(busy, 0), 1))
                yield {"cpu": cpu, "memory": memory, "load": load}
            before = ticks, idle
    finally:
        process.close()
