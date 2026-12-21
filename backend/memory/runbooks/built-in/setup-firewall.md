# Set up the firewall
Denies incoming connections except SSH and the ports the operator names, with ufw on Debian or Ubuntu.

## Parameters
- The host. The ports to open and from where (everyone, or addresses); nothing but SSH is the
  default. From where SSH is allowed, if not from everyone.

## Before you start
- Debian or Ubuntu, else stop and say so.
- What is there now: `ufw status verbose`, `nft list ruleset`, `iptables -S`. Rules that
  something else manages (firewalld, a hand-written nftables.conf, Kubernetes): stop and ask.
- `ss -tulpn`: what listens and would be cut off. Show the operator the ports that are in use
  and not on their list, and ask about each.
- The port sshd really listens on (`sshd -T | grep -i '^port'`) and the address you are
  connected from (`echo $SSH_CONNECTION`).
- Docker publishes ports past ufw: say so, and that those are closed in the compose file (bind
  to `127.0.0.1`), not here.

## Steps
1. `apt-get install -y ufw`.
2. `ufw default deny incoming`, `ufw default allow outgoing`.
3. SSH first: `ufw allow <ssh port>/tcp` (or `from <address>`; then your own address must be
   among them, or ask).
4. One rule per port the operator named.
5. Show `ufw show added` and wait for the operator's yes. Before enabling, a way back:
   `echo 'ufw disable' | at now + 5 minutes` (install `at` if missing).
6. `ufw --force enable`.

## Verify
In a second terminal (`open_in_tab`) a new SSH connection works; `ufw status verbose`; the
named ports answer. Then remove the way back (`atrm`), and say that you did.

## Undo
`ufw disable`; `ufw delete <rule>` for one rule.
