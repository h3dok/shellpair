---
description: Any task on a Juniper device; load it before the other Junos skills. How to type commands, the change procedure with commit confirmed, pauses, what needs approval.
---

# Junos: how to work with it here

Read this FIRST for any Juniper device. Platform scenarios: `skill_junos-ex-qfx` (switches),
`skill_junos-mx` (routers). Checked on EX4300 (Junos 20.4) and QFX5200 (Junos 23.4); MX is not.

## Typing commands
Checked on a QFX (shared terminal, login lands in the CLI).
- **One CLI command per line, several lines per call.** Put the commands of one step into one
  `run_command`, separated by newlines: the platform types them one by one, each when the prompt
  is back. A line the device refuses (`syntax error`, `unknown command`) stops the rest, and
  `stderr` says which lines were not sent.
- **`;` does NOT work** in this CLI, neither in operational nor in config mode: the whole line
  fails with `syntax error, expecting <command>` and nothing runs.
- **Reading**: join the reads of one check into one call (a line each) and filter every one:
  `| match <regex>`, `| except`, `| count`, `| last N`,
  `show configuration <path> | display set`. `| head` does not exist. No pager shows up here, so
  `| no-more` is not needed.
- **Configuring**: `set` / `delete` lines in batches of about 10 per call; end the last batch
  with `show | compare`.
- **Config mode stays open between calls**: type `configure` once. Inside it `show | compare`,
  `status`, `rollback`, `commit` work as they are; operational commands need `run`
  (`run show system commit`). Leave with `exit`.
- Do not use `load set terminal` / `load merge terminal`: they wait for a Ctrl-D that you cannot
  send, so the terminal hangs until the timeout. Send the `set` lines themselves.
- Never `exit` config mode with uncommitted edits: it asks "Exit with uncommitted changes?" and
  holds the terminal. `rollback 0` first (it answers `load complete`) when the edits are to be
  dropped.
- `show system commit` is newest first and 50 entries long, so `| last N` shows the OLDEST
  commits. Read the top: `show system commit | match "^[0-2] |rollback|<your comment>"`. A comment
  is printed on the line below its entry. A confirmed commit that still waits is marked
  `commit confirmed, rollback in 1mins` / `rollback pending`.
- A successful commit answers `commit complete` (`commit check`: `configuration check succeeds`).
- When a `commit confirmed` runs out (61 s after it), the device prints "Commit was not
  confirmed; automatic rollback complete" into the terminal by itself and adds an entry
  `by root via other`. That is the rollback, not an error. The config session stays open with an
  empty candidate. To see it happen, `wait` 70 s.

## Go easy on the device
The routing engine is a weak CPU that also runs the protocols, and it is still busy for a while
after a commit returns.
- After `commit confirmed`, `commit` and `rollback N` call `wait` for 3-5 s before the next command.
  The `wait` is a step of its own, sent after the commit has returned: in one batch with the
  command it runs at the same time and pauses nothing.
- Never calls in parallel to one device. Waiting for a state (link, LACP, neighbour): `wait`
  10-30 s between checks.
- A slow, empty or odd answer right after a commit = the device is busy: `wait` and repeat once.

## Change procedure (MANDATORY)
1. **Preview.** `configure`, `show | compare` (one call, two lines) must be empty (otherwise someone's pending edits
   would ride along: stop and tell the operator). Then the batches of `set` / `delete` lines, the
   last one ending with `show | compare`. Show the operator the diff and STOP: no commit, no
   `exit`, no `rollback 0`. The edits stay in the candidate.
2. **Wait for the operator's explicit yes.** If they want it different, edit the candidate and
   show the new diff. `rollback 0` only when they say to discard.
3. **Apply with the rollback timer**: `commit check`, `commit confirmed 1 comment "<what>"` (one
   call, two lines). Never the final `commit` in the same call: the timer is what brings the device back if the change
   breaks something or cuts access.
4. **`wait` 3-5 s, then verify** that nothing broke: the top entry of `run show system commit` is marked `commit confirmed, rollback in ...`,
   plus the one or two checks that matter for this change (link, LACP, neighbour), decided
   beforehand. If something is wrong or access is lost, do nothing: the device rolls back by
   itself after the minute.
5. **Final commit** when all is fine: `commit comment "<what>"`, `wait` 3-5 s, then `exit` and
   check that the top entry of `show system commit` no longer carries that mark. If the minute ran out
   first, the change was rolled back: repeat from step 1.
6. Host notes: what changed and the date.
- **Undo is `rollback`**: Junos keeps the last 50 commits. `show | compare rollback 1` shows what
  the last commit changed; `rollback 1` + commit (through this same procedure) reverts it.
- **Management path** (mgmt interface, the route to us, `system services`, login / auth, filters
  on `lo0`, the trunk that carries the management VLAN) is the lockout risk: change it alone,
  nothing else in the same commit.
- If the host notes say a change is already done, check the real config first.

## Things that bite
- `configure` is shared: everyone edits one candidate, and a commit ships other people's pending
  edits too. That is why step 1 starts from an empty diff.
- `set` adds or merges; it never removes siblings. Access -> trunk, or another VLAN on an access
  port, needs a `delete` of the old `interface-mode` / `vlan members` first, or the commit fails.
- `delete <path>` removes the statement AND EVERYTHING BELOW IT: `delete interfaces xe-0/0/1`
  wipes the interface, `delete interfaces xe-0/0/1 description` one knob. Look at the path first
  (`show configuration <path> | display set`).
- `load override` replaces the ENTIRE config: never without approval.
- `show | compare | count` also counts the `[edit ...]` header and braces. Count objects instead:
  `show | compare | match "^\+ +description" | count`.

## Approval-worthy (the operator must say yes first)
`request system reboot|halt|power-off|zeroize|snapshot`, `request system software add|delete`,
`request chassis routing-engine master switch`, `load override`, `rollback N` + commit, a `delete`
of a whole interface / protocol / system / routing-instance subtree, changes to `system login` /
`services` / `lo0` filters, disabling or changing an uplink or LAG that carries traffic, `clear`
commands that flap sessions (`clear bgp neighbor`; statistics and arp are fine). The platform
does not stop them: apply the list yourself.

## What to keep in the host notes
Model, Junos version, ELS or not (EX/QFX), standalone / VC / dual RE, the management interface and
how it is reached, whether the login lands in the CLI or in a shell, a summary of the LAG / VLAN
design.
