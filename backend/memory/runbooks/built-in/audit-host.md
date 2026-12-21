# Audit a host
Security and health: what the host is, what it exposes, what is broken and what should be closed. Reads only, changes nothing.

## Parameters
- The host (all hosts of the session when none is named, one after another).

## Steps
Join the reads into as few calls as you can and limit every output. Most of them need sudo.
1. What it is: OS and kernel, uptime, CPU, memory, virtualization (`systemd-detect-virt`).
2. Resources: load, memory and swap, `df -h` and `df -i`, the largest directories of a file
   system above 80 %.
3. Errors: `systemctl --failed`, `journalctl -p err -b` (the last 50), OOM kills, disk errors
   in `dmesg`.
4. What listens: `ss -tulpn`, each port with its process and its address. Apart: what listens
   on all addresses, and what is a database, a cache, a queue or an admin panel (MySQL,
   PostgreSQL, Redis, MongoDB, Elasticsearch, RabbitMQ, the Docker API on 2375).
5. What is reachable from outside: the firewall (`nft list ruleset`, `ufw status verbose`,
   `iptables -S`) and its default policy for incoming. With Docker: `docker ps` with the
   published ports, they pass by ufw. Whether the host has a public address. A provider
   firewall in front you cannot see: ask.
6. SSH: `sshd -T` for `permitrootlogin`, `passwordauthentication`, `pubkeyauthentication`,
   `permitemptypasswords`, `port`, `allowusers`; the `authorized_keys` of every user (how many
   keys, their comments, never the keys); failed and accepted logins of the last week and
   where from; fail2ban or the like.
7. Accounts: users with a shell, with UID 0, with an empty password (`passwd -S -a`), who has
   sudo and where it is `NOPASSWD`.
8. Software: pending updates, security ones apart, whether they install by themselves, a
   release past its end of life, `/var/run/reboot-required`.
9. What runs: services and containers that are enabled but that nothing seems to use,
   containers that are `--privileged`, on the host network or mount `/var/run/docker.sock`,
   images on `latest` or years old.
10. Files and jobs: SUID files outside the system directories, world-writable files in `/etc`
    and in the web roots, secrets readable by everyone (`.env`, keys, backups, database dumps),
    the cron jobs and timers of every user.
11. Web: TLS certificates and when they expire, plain HTTP that does not redirect, admin pages
    (phpMyAdmin, Adminer, dashboards) open to everyone.
12. Backups: whether they run and where to (ask if you find none).

## Report
A note shown with `open_in_tab`: what the host is, then the findings sorted by how bad they
are: open to the internet and exploitable first, then what is broken or about to be, then what
should be closed, then what would be better. For each: the line that shows it, why it matters,
the exact change that fixes it and what the change could break. Do not print secrets you came
across: name the file. Do nothing of it unasked; ask which findings to fix. Bring the host's
notes up to date.
