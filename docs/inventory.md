# Inventory

Details moved out of `AGENTS.md` (read when working in this area).

- **One installation is one user**: nothing has an owner. The API needs a login (DRF's default
  `IsAuthenticated`, the plain async views check `request.auser()` themselves) and that is all;
  group, SSH key and MCP server names are unique in the installation.
- Model: `Group` (switcher in the sidebar) → `Node` folders (adjacency list: `parent` + `position`,
  arbitrary depth) → `Host` (`node` null = group root). Moves go through `apps/inventory/tree.py`
  (`POST /api/inventory/tree/move/`, cycle-safe). With `group_id` a host or a folder (with everything
  inside) goes to another group, "Move to group" in the row's menu (to the root of that group; there while there is more
  than one group). Host names are unique in a group, so a move that brings a taken one is refused. `GET /api/inventory/groups/<id>/tree/` returns the
  nested tree.
- Logins: `Credential` belongs to a user only (no name, no group: shown as `username · hint`) so any of
  their hosts can reuse it; it is a user name plus either a password (`auth_type=password`, encrypted) or one of
  the user's `SSHKey`s (`auth_type=key`, `ssh_key` FK, PROTECT). `SSHKey` = key pair kept in the DB:
  generated on the server (ed25519) or imported (a passphrase is only used to decrypt it, the key is
  stored without it, Fernet-encrypted at rest). The API returns the public key and fingerprint only;
  the user installs the public key in `authorized_keys` on the host themselves. Managed in the
  **Settings tab** (Settings in the user menu; a singleton tab after the session tabs,
  `workspace-store` `SETTINGS_TAB`; sections in menu groups (`GROUPS` in `settings-tab.tsx`): Agent: API key, Memory (`AGENTS.md`); VPN: WG Server, WG Client; SSH: Logins, SSH keys; Integrations: MCP servers); `/api/inventory/ssh-keys/`,
  `/api/inventory/credentials/`. Importing encrypted OpenSSH keys needs
  `asyncssh[bcrypt]`.
- Sidebar (`frontend/src/components/workspace/app-sidebar.tsx`): a header row level with the
  top bar (`workspace.md`) with three tabs (hosts, notes, session history) that pick what is below
  (`sidebarView` in the workspace store). Every view starts the same way: `SidebarPanelHeader`
  (the name or the switcher, the full width) and under it `SidebarSearch` (the search box and the
  view's icon buttons in one row; `workspace/panel-header.tsx`). Hosts: `GroupSwitcher` is the
  name (select a group, add/edit/delete), `HostTree` below; its search is a filter in the browser, by
  host name, address and folder name. Notes: `NotesPanel` (see `notes.md`). The footer keeps the
  saved layouts, the user name and the theme switch. Folders and hosts are draggable
  (`@atlaskit/pragmatic-drag-and-drop`, optimistic update in `useMoveItem`); each row has a "⋯" menu.
- **Online status** (`apps/inventory/probe.py`): a TCP connection to the host's SSH port, opened
  and closed, a second at most and all hosts at once; nothing is sent, so it says the port
  answers, not that the login works. A host behind a jump host is not tried (`online: null`).
  A host that answered gets `Host.last_seen`. It runs only when asked: `GET
  /api/inventory/groups/<id>/status/` = `{host id: {online, last_seen}}` (`useHostStatus`: when
  a group is shown, every two minutes while the tree is on screen, and on the tree's Refresh
  button, and after the host dialog saves, which does not wait for it), and the agent's
  `list_hosts`. There is no background job. In the tree a host's
  mark is a status bar (a short vertical line: green online, grey offline
  with the name dimmed, faint while not known), with "last seen …" in the row's tooltip.
  Tests: `tests/test_probe.py`.
- A host's "⋯" menu: Open console, Edit host, Move to group, Clone host (the create dialog filled in from the host:
  same folder, login and jump host, the same name (to be changed:
  it is unique in a group), no host key; the notes start empty, they
  are about the original machine), Reset key, Delete.
  "Test connection" is only a button of the edit form (a failed console open shows its error on the row).
- Host form picks one of the user's logins or creates one inline (`LoginFields`, shared with `LoginDialog`).
  Secrets are write-only: the API never returns them.
- Hosts have no OS/tags fields: `notes` is the agent's memory of the host (role, installed software,
  configuration: the current state). The agent sees it in its context, and `update_host_notes` (append =
  dated entry, replace = rewrite, max 8000 chars) is the only way it writes it; the rule for what
  to write there is `backend/memory/host-notes.md`. `Host.production` (switch in
  the host form) marks the host PRODUCTION for the agent, which then asks before it changes anything.
- A group's `description` is the agent's memory of the group, next to the hosts' notes: it is in
  the prompt of every session that uses a host of the group, the operator edits it in the group
  dialog and the agent rewrites it with `update_group_description` (see `agent.md`, "Hosts and groups").
- The agent writes both texts while a form may be open, so the forms read them afresh when they open and send
  them only when edited, with the text they started from (`notes_was`, `description_was`): when it is not
  the text any more the save is refused (`refuse_stale` in `serializers.py`).
- **Web links** (`Host.extra["web"]`, "Web" in the host form under the address): links to the host's
  web interfaces (Zabbix, a panel), `[{"url", "icon"}]`. `Host.extra` is a JSON object with one key
  per feature that is not SSH; the API shows a key as a field of its own (`web` in `HostSerializer`,
  http(s) only, a name without a dot is allowed) and a save changes only the keys it sent. `icon` is
  a name of `WEB_ICONS` (`host-icons.tsx`, lucide; the backend does not know the set, an unknown name
  is a globe). The tree returns them with the host and the row shows them as icons right after the name,
  each an `<a target="_blank">`; a clone copies them. The form adds `https://` to an address typed
  without a scheme and drops empty rows. The agent does not see them.
- Changing a host's address/port clears the pinned host key; any host/credential change calls
  `hub.invalidate(host_id)` so new sessions reconnect with the new settings.
- **Jump host** (`Host.jump_host`, "Connect through" in the host form: a host marked with
  `Host.is_jump_host`, the "Jump host" checkbox, or directly). The mark only filters that list: a
  host already chosen stays in it and keeps working when its mark is taken off.
  `ssh.load_target` carries the chain in `ConnectTarget.jump` and `ssh.connect` opens
  a connection to the jump host first and passes it as asyncssh's `tunnel`; everything else
  (terminals, SFTP, the agent, "test connection") goes through `connect` and needs no change. That
  connection is the target's own, closed with it (not the hub's shared one of the jump host, which
  goes with its last terminal). Each host keeps its own login and pinned key. The serializer
  refuses a loop, `load_target` refuses one that got into the database; a change of a host also
  invalidates the hosts reached through it. Tests: `tests/test_jump_host.py`.

