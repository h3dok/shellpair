# Automatic security updates
Turns on unattended-upgrades for security updates on Debian or Ubuntu, without automatic reboots.

## Parameters
- The host (one of the session's hosts). A time for automatic reboots, only if the operator
  asked for them.

## Before you start
- Debian or Ubuntu, else stop and say so.
- `dpkg -l unattended-upgrades`, `cat /etc/apt/apt.conf.d/20auto-upgrades`,
  `systemctl is-enabled apt-daily.timer apt-daily-upgrade.timer`: when it already works, show
  its settings and the last run (`/var/log/unattended-upgrades/unattended-upgrades.log`) and stop.

## Steps
1. `apt-get update` and `apt-get install -y unattended-upgrades`.
2. `/etc/apt/apt.conf.d/20auto-upgrades`:
   ```
   APT::Periodic::Update-Package-Lists "1";
   APT::Periodic::Unattended-Upgrade "1";
   ```
3. Our settings in a file of their own, `/etc/apt/apt.conf.d/52unattended-upgrades-local`, so
   the package's `50unattended-upgrades` stays untouched (its default origins are the security
   ones):
   ```
   Unattended-Upgrade::Automatic-Reboot "false";
   Unattended-Upgrade::Remove-Unused-Kernel-Packages "true";
   ```
   With a reboot time from the operator: `Automatic-Reboot "true"` and
   `Automatic-Reboot-Time "<HH:MM>"`.
4. Docker is installed from its own repository and is not among those origins: say so, its
   updates stay manual.
5. `systemctl enable --now apt-daily.timer apt-daily-upgrade.timer`.

## Verify
`unattended-upgrade --dry-run --debug 2>&1 | tail -30` ends without errors and lists the
allowed origins; `systemctl list-timers 'apt-daily*'` shows the next run. Say that a kernel
update still waits for a reboot (`/var/run/reboot-required`).

## Undo
Set both lines of `20auto-upgrades` to `"0"` and remove `52unattended-upgrades-local`.
