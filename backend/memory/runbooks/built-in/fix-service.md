# Fix a service
Finds why a service or a container is down or misbehaves, names the cause, then fixes it.

## Parameters
- The host and the service (a systemd unit, a container or a compose project). What is wrong,
  as the operator sees it, and since when.

## Steps
1. Its state: `systemctl status <unit>` and `systemctl cat <unit>`, or `docker ps -a` and
   `docker inspect` (exit code, restart count, OOMKilled).
2. Its last words: `journalctl -u <unit> -n 100 --no-pager`, or `docker logs --tail 100`; the
   first error after the last start is the one that counts, not the last line.
3. Around it, in one call: `df -h` and `df -i`, free memory and OOM kills (`dmesg | grep -i oom`),
   whether its port is taken by something else (`ss -tulpn`), what it depends on (database,
   network, a mount), what changed lately (`/var/log/apt/history.log`, the newest files in its
   configuration, the reboot time).
4. Its own check of the configuration when it has one (`nginx -t`, `sshd -t`, `apachectl -t`,
   `docker compose config -q`).
5. Name the cause to the operator with the line that shows it, and the fix. When you are not
   sure, say what else it could be. Wait for their yes.
6. One change, then start it and look again. Do not restart in a loop, and do not reinstall
   or wipe its data to make it start.

## Verify
It is active and stays so for a minute (`wait`), answers on its port, and its log is clean
since the start. Say whether it will come back after a reboot (`is-enabled`, restart policy).

## Report
The cause, what you changed, what would keep it from happening again. Write the cause to the
host's notes.
