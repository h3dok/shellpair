# Agent files

The agent keeps its own files here. You can read and edit them. These files are permanent:
upgrading ShellPair does not touch them. A deleted folder comes back, but empty.

| Folder | What is there |
| --- | --- |
| `plan/` | Plans the agent wrote as documents. |
| `runbooks/` | Your procedures, called by name in the chat. |
| `skills/` | What the agent learned about particular equipment and tools. |
| `mcp/` | The agent's notes on the connected MCP servers. |
| `groups/` | Longer notes about a group of hosts, such as a network map or an address plan. |

Files the agent copies from a host land in `agent/` unless you name another place.

## Runbooks

A file `runbooks/restart-app.md` is called as `/restart-app` in the chat.

- The file name may have lowercase latin letters, digits and hyphens.
- Start with `# Title` and one line on what it does: the menu shows both.
- A subfolder is a group of the menu.
- A runbook of yours replaces a built-in one with the same name.
- `/new-runbook` asks the agent to write one.

## Other things the agent remembers

These are not files in this folder: standing notes are in **Settings → Memory**, host notes and
group descriptions are edited with the host and the group.
