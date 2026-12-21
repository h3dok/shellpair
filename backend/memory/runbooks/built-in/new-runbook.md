# New runbook
Save what was done in this conversation as a runbook to call again.

Write a runbook from what you did in this conversation (or from what the operator describes
after the command) and save it with `notes_write` to `agent/runbooks/<name>.md`, then show it
with `open_in_tab`.

- `<name>` is the command the operator will type: lowercase words joined with `-`, what it does
  (`install-docker`, `renew-certs`). Ask before you overwrite an existing file.
- The first line is `# Title`, the second one sentence on what the runbook does: the menu shows
  both.
- Then, as short as you can: **Parameters** (what differs from run to run: the host, a version, a
  domain; never a password or a key), **Before you start** (what to check, when to stop),
  **Steps** (the commands that worked, in order, with the parameters as `<placeholders>`; leave
  out what you tried and dropped), **Verify** (how to tell it worked), **Undo**.
- Write it for yourself in a later session on another host: no names, addresses or paths of this
  one unless they are a parameter, and say what the step is for where the command does not.
