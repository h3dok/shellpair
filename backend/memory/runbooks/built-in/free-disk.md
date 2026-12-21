# Free disk space
Finds what filled the disk and cleans what is safe to clean; asks about the rest.

## Parameters
- The host. The file system, when the operator named one (else every one above 80 %).

## Steps
1. `df -h` and `df -i`: space or inodes, and on which file system.
2. What takes it, staying on that file system: `du -xh --max-depth=2 <mount> | sort -h | tail -25`
   with sudo, then deeper into the largest. Deleted files still held open:
   `lsof +L1` (restarting the process frees them).
3. The usual places, with their sizes: `journalctl --disk-usage`, `/var/log`, `/var/cache/apt`,
   old kernels, `/tmp` and `/var/tmp`, `docker system df`, core dumps, snap revisions, backups
   and dumps left in home directories.
4. Show the operator the list: what you would clean and how much each gives, apart what is
   theirs to decide. Wait for their yes.
5. Safe after that yes: `journalctl --vacuum-size=200M`, `apt-get clean`,
   `apt-get -y autoremove --purge`, rotated logs (`*.gz`, `*.1`) older than a month.
6. Only item by item, each named: `docker image prune -a`, `docker builder prune`, unused
   volumes (they are data), application logs, backups, dumps, anything in a home directory.
   Truncate a log that a process holds open (`truncate -s 0`), do not delete it.

## Verify
`df -h` before and after. Say what will fill it again and what would stop that (logrotate, a
journal limit in `journald.conf`, log limits for Docker): offer it, do not do it unasked.
