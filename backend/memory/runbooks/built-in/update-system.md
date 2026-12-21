# Update the system
Installs the pending package updates on Debian or Ubuntu and says what needs a restart.

## Parameters
- The host (one of the session's hosts). Only security updates, if the operator said so.

## Before you start
- `. /etc/os-release; echo $ID $VERSION_CODENAME` must be Debian or Ubuntu: on anything else
  stop and say so.
- `apt-get update`, then `apt list --upgradable`: nothing pending, say so and stop.
- `df -h / /boot` (stop under 1 GB free), `apt-mark showhold`, a `dpkg` left half-done
  (`dpkg --audit`).
- Tell the operator what will be updated, apart what restarts with it: the kernel, Docker (its
  containers restart), databases, the web server, `openssh-server`. Wait for their yes.

## Steps
1. `DEBIAN_FRONTEND=noninteractive apt-get -y -o Dpkg::Options::=--force-confold upgrade`: the
   configuration files stay as they are. Never `dist-upgrade` or a release upgrade here; say
   which packages were kept back and why.
2. `apt-get -y autoremove` after showing what it removes.
3. What still runs old code: `needrestart -b` when it is there, else
   `/var/run/reboot-required` and `/var/run/reboot-required.pkgs`. Restart services one by one
   and check each; reboot only on the operator's word.

## Verify
`apt list --upgradable` is empty or has only what was kept back, `systemctl --failed` is empty,
the services that restarted answer. After a reboot: `wait`, then `uname -r` and the same checks.

## Undo
There is none for a package upgrade except installing the old version (`apt-get install
<package>=<version>`, the versions are in `/var/log/apt/history.log`).
