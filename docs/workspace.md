# Workspace (tabs and sessions)

Details moved out of `AGENTS.md` (read when working in this area).

- Layout: sidebar | content. The content is dynamic tabs. **Every tab is an `AgentSession`** and
  everything in it is a pane (see "Panes"); Settings is the one tab that is not a session. Which
  tabs are open and which is in front is per device (localStorage,
  `frontend/src/lib/workspace-store.ts`); what is open IN a tab, how it is arranged, the hosts and
  the conversation are the backend's.
- **Sidebar** (`workspace/app-sidebar.tsx`): its header row, level with the top bar, starts with
  the button that hides it (`SidebarTrigger`, also Ctrl+B; while the sidebar is hidden the top
  bar shows the same button at the same place, the top left corner), then at the right edge, as
  tabs, the views (`sidebarView`): **Hosts**, **Notes** and **Session history** (`session/session-history.tsx`).
  It is resized by dragging its right edge (`workspace/sidebar-resizer.tsx`, width in the store as
  `sidebarWidth`, double click resets, dragged under ~120px it hides).
- **Top bar** (`workspace/top-bar.tsx`), the first row of the content: the bookmarks (see
  "Bookmarks") and, on the right, the quick access, which does not depend on the tab in front:
  "My keys" (the SSH keys by name, a click copies the public half, the button says "Copied" for a moment; "New key" at the bottom) and "Quick note" (a new draft). On a small
  screen (under 768px) "My keys" and "Quick note" are not shown. The
  controls of the tab itself are a row below, in the tab bar.
  It has the sidebar's background and buttons without a border, to read as the app's strip and not
  as part of the tab.
- **Tab bar** (`workspace/tab-area.tsx`): the tabs, then a "+" that is always last: a new tab with
  the agent chat as its one pane (hosts, notes and files are added in the tab). On the right,
  behind a left border: the session bar of the tab in front; on a small screen it is a row of its
  own under the tabs, with the list of panes taking the room the buttons leave.
  A tab's icon says what it holds (`tabKind`, from its panes in the store): a terminal, terminals,
  a note, a file, a file browser, the chat alone, or a grid for a mix; the snippets do not count.
  Its tooltip lists the panes ("2 terminals, chat"). While the agent works the icon is its blinking
  mint cursor, while it waits for an answer a still amber one (the session's `state`/`run` events).
- **User menu** (`workspace/user-menu.tsx`, the last row of the sidebar; the header row of the
  sidebar picks its view): **Settings**, then the per-device look of
  the app, kept in localStorage like the workspace: **Theme** (`lib/theme.ts`) and three text sizes,
  each `-  13px  +` within 11-15px, by default 14 for the text and 13 for the terminals and the
  editor (`lib/font-size.ts`): **Text size** of the interface, **Terminal** and **Editor**; last **Sign out** (with its confirmation).
  Beside the name, always in sight (`workspace/update-button.tsx`): an icon that checks for a newer release, or
  an amber "Update" (the version in its tooltip and popover) while there is one (`docs/deploy.md`); neither in the dev stack, which has no version. The interface
  size is the CSS variable `--app-font-size` that `text-sm` reads (`text-xs` is one px less) and the
  file trees take through `--trees-font-size-override` (`globals.css`; the shadcn fields, 16px on
  a small screen by their own classes, take it there too, and `maximumScale: 1` in the viewport of
  `app/layout.tsx` keeps iOS from zooming to a field under 16px); heights and spacing do not
  change. The editor size is `--editor-font-size`, read by `workspace-editor.tsx` (`--diffs-font-size`
  and a 1.54 line height in its `unsafeCSS`). The terminal size is applied live to every open xterm
  (refit, so the SSH session gets the new rows and columns). The two CSS variables are set before
  hydration by `THEME_INIT_SCRIPT` (`lib/theme-script.ts`), so there is no flash.
- Opening things (`lib/sessions.ts`, each makes a new session with its panes): a host in the
  sidebar → a tab with its terminal; a note → the tab that has the note alone, else a new such
  tab (also when the note is a pane next to others somewhere); "open in a tab" of a file in the file browser → a tab with that file; the "+" of the
  tab bar → a tab with the chat. Closing the last pane of a tab closes the tab (`closePane` in
  `lib/panes.ts`, the chat counts as a pane); a tab left empty by another device shows "Nothing is
  open in this tab". Anything else is added to a tab
  by dropping it there: a host or a note from the sidebar, a file from the file browser's tree.
  Nothing here talks to the model: the agent is asked only when a message is sent in the chat,
  and everything else works without an API key.
- **Panes are the backend's** (`AgentSession.panes`, `apps/agent/panes.py`, `lib/panes.ts`): ids
  `"7"`, `"7:2"` (terminals on host 7), `note:<path>`, `file:<host>:<path>`, `files:7`, `files:7:2`
  (file browsers opened on host 7), `snippets` (see "Snippets"), `agent` (the chat). `POST /api/agent/sessions/<id>/panes/`
  (`{pane}`, or `{terminal: <host>}` / `{browser: <host>}`: the backend picks the key) and `…/panes/close/` (`{pane}`) answer with
  the new list, and every device gets a `panes` event (`SessionTab` listens whether or not the
  chat is open; `useSessionEvents` shares one socket per session). The store's tab
  (`SessionTab`: `terminals`, `notes`, `files`, `browsers`, `agentOpen`/`agentHidden`) is a copy
  that `applyPanes` replaces. A terminal, file or file browser pane brings its host into the session's
  hosts; a host removed from them takes those panes out of the tab (`panes.drop_host`). A new
  kind of pane is an id shape in `panes.kind`, a leaf in `tilesOf` and a component in
  `SessionPanes`.
- **Panes hidden from the agent** (`AgentSession.hidden_panes`, `POST …/panes/hide/`
  `{pane, hidden}`, the "No agent" switch in a pane's header, `HideToggle`): a terminal, note or
  file the operator keeps to themselves (file browsers, the snippets and the chat cannot be hidden). The
  agent is not told about a hidden pane (`panes.visible` feeds `tab_instructions`, and the chips
  under the composer leave it out), `read_terminal` answers "not open" for a hidden terminal, and
  commands never go into one: the agent's terminal on a host is the first that is not hidden
  (`panes.agent_key`), and `panes.agent_terminal` opens a new one when all are. It hides the
  pane, not the data: a hidden note can still be found with the notes tools, a hidden file read
  with `read_file`. A note with a dot name (a draft in `.drafts/`) is hidden from the start and for good
  (`panes.secret`): its data is out of the agent's reach anyway.
- **Session bar** (`SessionBar` in `session-tab.tsx`, rendered by the tab bar): the controls of
  the tab in front, so a tab has no row of its own above its panes. It shows only what applies:
  in this order, the icon buttons make all panes equal and save as a layout once the tab has more
  than one pane, "Type in all" (a terminal and a keyboard icon) once the tab has two terminals,
  **Snippets** (shows or hides the snippets pane) once it has a terminal, and **Agent** (shows or
  hides the chat), the two with a text; nothing for
  Settings or a session that did not load. A terminal is opened by its host (the sidebar, a drop,
  the host's chip above the chat's input); there is no host picker.
  Every panel header (terminal tile, files, agent, editors) is a `workspace/panel-header.tsx`
  `PanelHeader`: 32px, text-xs, 14px icons. The agent chat has none while it is the only pane of
  the tab (the session bar's **Agent** closes it). A terminal always has its header: the "No agent"
  switch, **SFTP** (one more file browser, on that terminal's host), search, one more terminal,
  close.
  Only two backgrounds exist: the canvas (`--sidebar`: the sidebar, the top bar, the tab bar, the gaps)
  and `--background`, the panes: tiles on the canvas, `--tile-gap` apart (`start`/`size` in
  `terminals.tsx`; no gap and no frame at the sides on a phone).
- **Colours ("Pair")** (`globals.css`): the operator is amber (`--you`), the agent is mint (`--agent`),
  and these two say only who acts: the operator's messages, the marked terminal header and the
  cursor are amber, the agent's header, "Thinking" and its running command are mint, and the
  terminal cursor turns mint while that command runs (`terminalTheme`). `--primary` is amber: a
  button is the operator acting. Do not use them for a state (online is green) or as decoration.
  The mark (`components/logo.tsx`, `app/icon.svg`, `app/favicon.ico`) is the two cursors.
- **Giving things to the agent** (`SessionChat`): the row above the composer lists what the agent
  has; the field itself holds only what the operator types or pastes. Dropped on the composer:
  a host from the sidebar joins the session without a terminal, a folder brings every host in it
  and below (`hostsUnder`); a note or a file of a host is **given without being opened**
  (`AgentSession.attached`, `POST …/sessions/<id>/attach/` `{item, attached}`, `panes.attach`;
  a file's host joins the session). The chips are the session's hosts, then the notes and files
  the agent is told about: the attached ones and those open in the tab that are not hidden from
  it. A click shows the pane (or opens an attached one as a pane); the "x" removes the host, or
  takes the note or file away: it is detached and its pane closes. While something is dragged
  that the composer takes, it is outlined (`AGENT_DROP` and `data-note-drop`: the pane around it
  ignores that drop); with nothing given yet the row says what can be dragged there.
- Everything in a tab is a **pane** (`SessionPanes` in `components/session/terminals.tsx`): the
  terminals, file browsers and the agent chat are tiles of one arrangement and all work the same
  (a single pane fills the tab; no sub-tabs, no switch). A pane is
  moved by dragging its header onto another pane (the nearest edge decides the side) and resized by
  the border between two panes: only the panes that touch the border change, however the splits are
  nested (`moveDivider` in `lib/terminal-layout.ts` moves them and fits the weights again; the
  other panes keep their size). Dropped within `EDGE` px of an edge of the tab, a pane (or a host)
  takes that whole side of the tab instead (`Place.target: null`; a strip along the edge shows it).
  The arrangement is a tree of splits (`lib/terminal-layout.ts`, pure functions: `row`/`column` nodes with
  weights, leaves = the pane ids: terminal keys, note, file and file browser leaves, and `AGENT`; `SessionTab.layout`, missing = the automatic
  one: the grid of tiles, then the file browsers, then the agent (a third, `AGENT_SHARE`)). `reconcile(layout, terminals)` is the one place that makes a tree match the
  tab. A file browser is a tile like the others and leaves the tree when closed; it opens as a
  column of the whole tab, left of the chat, taking room from all the tiles (`addColumn`, which
  `remove` undoes exactly). Only the chat is always a leaf, closed or not (`arrange(layout, hidden)` gives it no
  room then, its share goes to the tiles beside it), so it comes back where the operator put it;
  `EMPTY` stands for the terminals while none is open and the first terminal takes its place;
  its "No terminal open" block is shown only while the tab shows nothing at all (with the chat
  open it is hidden like the closed chat, so a single pane fills the tab).
  Sizes are per tab, in the layout; there are no global panel widths. All panes are
  absolutely positioned children of one container (`Pane`), keyed by id, so moving one never remounts a
  terminal or the chat. A terminal is added by its host: a host dragged from the sidebar onto a tile (the nearest
  edge decides the side), the "+" in a tile's header (one more terminal on the same host, to its right), or the host's chip in the chat. "Make all panes equal" (an icon button of the session bar) makes the panes equal again (`equalizeAll`: the dragged
  sizes go and the arrangement stays; a child holding two columns or rows of panes gets the room
  of two, so a grid beside the chat comes out even). A host new to the session is PATCHed into `host_ids` first, so the tab's agent may use it too.
  Drag data: `{kind: "host", id}` / `{kind: "pane", id}`; the sidebar tree ignores everything that
  is not its own (`isTreeDrag` / `isTreeDrop` in `host-tree.tsx`).
- **One pane at a time** (`SessionTab.onePane`, per tab and per device; always on a screen under
  768px, `useOnePane`): the tab shows one of its panes over its whole area and the session bar gets
  a list of the panes (`PanePicker` in `session-tab.tsx`) to pick the one shown
  (`SessionTab.focused`, read with `focusOf`: else the terminal last used, else the first pane).
  The switch is an icon button of the session bar (none on a small screen). The arrangement is not
  touched: `SessionPanes` gives the focused pane the whole rect and the others none, so they stay
  mounted and their terminals run; nothing can be moved or resized then, and "Make all panes
  equal" is not shown. A pane the operator opens or shows (`openPane`, `showPane`, a host chip)
  becomes the one shown; a pane that comes otherwise (the agent's `open_in_tab`, another device)
  becomes it too, but not while the chat is the one shown (`withPanes`), so the operator talking
  to the agent is not taken away from it. The Agent switch, while the chat is open but another
  pane is shown, shows the chat instead of closing it.
- **Terminals** are the backend's (`SessionHub.terminals`, keyed by session and key): the tile's
  WebSocket only attaches (`{type: "attach", session_id, key}`), which starts the shell when it
  is not running and replays its scrollback when it is, so a reload or another device lands in
  the same shell. Closing the tile closes the pane and with it the shell (without asking); closing
  the socket closes nothing. Closing the tab (`POST …/sessions/<id>/closed/`) ends what goes on in it: the
  agent run is stopped (`runs.end`: queued messages are dropped too) and the terminals are closed;
  deleting a session does the same. A question the agent waits on stays in the conversation. The
  app asks first only while a run is going (`requestCloseTab`, `closingTab`), also when closing the
  last pane closes the tab. Closing the browser sends nothing, so the agent and the terminals go
  on. A terminal nobody watched or used for a day is closed. `"7"` is the first terminal on host 7, the one the agent types into (it opens
  it itself when it runs a command, with nobody watching); `"7:2"` … are more on that host
  ("web-01 (2)"), which the agent can read (`read_terminal(terminal=2)`) but does not type into.
  `TerminalView` must not depend on `title` (a rename would reconnect the terminal). The
  persisted store is at version 2 (`migrate` keeps only which sessions are open).
- **Host load** (`apps/terminals/load.py`, `LoadBadge` in `terminal/terminal-view.tsx`): CPU, memory
  and load average over the top right corner of a terminal, yellow from 70%, red from 90%,
  hidden while its search is open. One loop per SSH connection reads `/proc` every 5 seconds in a channel of its own, never
  in the shared shell, while the connection has a terminal; its numbers go to the terminals of
  that connection as `load` messages and are not stored. A host without `/proc` (a network device,
  BSD) shows nothing. After an `ssh` typed in the terminal they are still those of the first host.
- **Search in a terminal**: Ctrl+Shift+F in it (Ctrl+F is the shell's), or the magnifier in the
  tile header (`openTerminalSearch`). `TerminalSearch` in `terminal/terminal-view.tsx` on
  `@xterm/addon-search`: it looks from the end up as the text is typed, Enter = one match up,
  Shift+Enter = down, Esc closes (so does a click beside the box while it is empty); the match is the terminal's selection. It searches what the
  browser's xterm holds (its scrollback), not the host.
- **Type in all terminals** (the "Type in all" switch, a terminal and a keyboard icon, in the session bar; `broadcast` in the
  workspace store, per tab, not persisted, so it is off after a reload): what is typed or pasted in
  one terminal of the tab goes to every terminal of it, the extra ones and other hosts included.
  It is done in the browser: `TerminalView` keeps the mounted terminals of each tab in `mounted`
  and `onData` calls each one's `type`. While it is on, every terminal shows a red "All" badge beside
  the name in its tile header (its tooltip explains it). The agent's commands are not affected.
- **Snippets** (`snippets/snippets-pane.tsx`, `lib/snippets.ts`): the operator's ready commands
  and scripts, for work without the agent. They are notes under `snippets/` (made by
  `Store.ensure`, edited under Notes → Snippets in the sidebar; the agent sees them like any
  note, and `memory/operator-notes.md` tells it what they are, so it can write one when asked). The pane (`SNIPPETS`, one per tab) is shown and hidden by the Snippets switch of the session
  bar, as a column of the tab like a file browser (`isColumnLeaf` in `terminal-layout.ts`): a collapsible
  block per folder, nested as the folders are (in a folder its folders come first, then its files),
  a button per file, named without its extension. What is collapsed is kept per device
  (`collapsedSnippetFolders` in the workspace store, by path under `snippets/`); a closed folder
  shows how many buttons it holds. A click reads the file anew and types it into the tab's
  `activeTerminal` (the terminal with the marked header, the last one clicked or focused) with `runInTerminal` in `terminal-view.tsx`:
  `term.paste` (bracketed paste when the shell asked for it, so a multi-line script reaches the
  shell as one input and a command that reads the terminal does not take its next lines;
  trailing whitespace dropped), then Enter; Shift+click leaves out the Enter. It goes through
  the terminal's own `onData`, so with "Type in all" on it reaches every terminal of the tab. The
  header says where it goes ("→ web-01", "→ all terminals"); **Edit** shows Notes → Snippets in
  the sidebar. Hovering a button half a second shows the first lines of its text (`HoverCard`,
  read while it is open). The **search** box above the blocks keeps the snippets whose name or
  folder has the typed text (at once, in the browser) or whose text has it (the notes search
  with `&under=snippets`, `Store.search(under=)`); Enter in it runs nothing. While searching every folder found is open and what was collapsed stays so. The button beside the box collapses or expands all folders (in the tabs view, those of the open tab). The **view switch** next to it (`snippetsAsTabs`, kept per device, on by default) shows the top folders as tabs under the search (off: one list of blocks), with the open tab's contents below (`snippetsTab`, a path; snippets loose in `snippets/` are the "other" tab): the search keeps only the tabs that have a match, and the open tab falls back to the first one when the saved one has none. Reload in the header reads the tree, the previews and the search again (snippets changed on another device or by the agent). The pencil in a preview opens that file in a new tab as a note (`openNoteTab`) to edit it. Nothing here talks to the model. **Its width is remembered** (per device, in the
  workspace store as `snippetsWidth`, px): a divider moved by the operator that changes the
  width of the snippets saves it (`commit` in `SessionPanes`), and the Snippets switch opens the
  pane at it (`fitSnippets` in `terminals.tsx`, `withWidth` in `terminal-layout.ts`: the room
  comes from the other tiles of its row in proportion, the chat keeps its size, no tile under the
  minimum). The width is set in the same update that first shows the pane (`openPane`'s `arrange`,
  run by `showPanes` for whichever list comes first: the answer or the session's `panes` event,
  which often arrives before it), so it never appears at the default width first. An arrangement saved
  with the session or a layout is not changed by it.
- Chat composer (`SessionChat`): screenshots/images pasted from the clipboard are downsized
  (`lib/images.ts`, max 1568px) and sent as AI SDK file parts (data URLs; the request limit is
  `DJANGO_DATA_UPLOAD_MAX_MEMORY_SIZE`). Model and effort are chosen per session (`ModelPicker`,
  stored on `AgentSession`). The model list is not in the code: `GET /api/agent/catalog/`
  (`apps/agent/catalog.py`) returns what `/v1/models` of every provider that is set up offers (id,
  label, supported efforts), cached for a day per provider (Django cache; dropped when a key or the local address
  changes; a provider that is down only adds to `error`, `?refresh=1` re-reads it; the frontend loads it once per page load). Picking a model
  or effort in a chat (a session PATCH) is remembered in `AgentSettings` (`model`, `effort`;
  blank effort = the model's own default) and a new session is created with it, on any device.
  There is no `SHELLPAIR_AGENT_MODEL`; before the first choice the default is a Sonnet from the list
  (`catalog.FALLBACK_MODEL` when the list is unknown). Markdown is
  rendered by Streamdown, which needs the `@source` lines in `globals.css` to be styled.
- **Model credentials**: the user's own Anthropic and OpenAI API keys and the address (with an optional
  key) of an OpenAI-compatible server, and nothing else (no claude.ai subscription login, no `ant auth login` profile, no `ANTHROPIC_*` or
  `OPENAI_*` keys from the environment). They are saved in the **Settings tab** (section "Models"). A key lives in `AgentSettings` (one row for the installation, `AgentSettings.current()`, Fernet-encrypted like host credentials) and is
  write-only: `GET/PUT/DELETE /api/agent/api-key/` (Anthropic) and `/api/agent/openai-key/` answer `{configured, hint, updated_at}` with
  the last four characters as the hint. `/api/agent/chatgpt/` is the ChatGPT sign-in: POST begins it (`{url}`), PUT `{address}` completes it, DELETE signs out and revokes; GET answers only `{signed_in}`. `GET/PUT /api/agent/local-models/` holds the server: PUT `{url, api_key?}`, answer `{url, key_hint}`; a new address without a key drops the saved key, so it is never sent elsewhere. `providers.py` passes them to the client explicitly;
  without the one the chosen model needs the chat request fails with a 503 that points to Settings, and
  `GET /api/agent/catalog/` reports `auth.configured` so the picker can show the hint first.
- **Saved layouts** (`SavedLayout` in `apps/agent/models.py`, `/api/agent/layouts/`, `lib/layouts.ts`):
  a session tab saved under a name (unique across groups). `data` is the frontend's own JSON
  (`LayoutData`: the session's hosts, its panes and the layout tree; layouts saved before
  panes existed are read by `panesOfSaved`), the backend only bounds its size (64 KiB). A POST with a name the user already
  has replaces that layout (`update_or_create`), so "save under the same name" and "save as new"
  are one dialog with a name field (`session/save-layout-dialog.tsx`, "Save layout…", an icon button of the
  session bar; `SessionTab.savedAs` prefills it; the dialog's tab id is `savingLayout` in the
  store because the bar unmounts when the pointer leaves). There is no PUT; a `PATCH` renames and
  refuses a taken name (open tabs follow the new one). The
  list is in the sidebar footer (`workspace/layout-list.tsx`, a row's "⋯" menu renames or
  deletes, delete asks first) and shows the chosen group's layouts: those with a host of that group, and those
  with no existing host at all (derived from `data.hosts`, nothing about groups is stored). Opening one (`useOpenLayout`) creates a **new** session with the hosts that still
  exist and an empty conversation, and `openRestored` builds the tab (`reconcile` drops leaves
  of hosts that are gone; the notes leave wherever else they were open). Terminals connect anew.
  Tests: `tests/test_layouts.py`.
- History (`SessionHistory`, a view of the sidebar): `GET /api/agent/sessions/?q=&group=&has_messages=1` searches title,
  conversation text (`search_text`) and host names; opening a session restores the conversation and
  reconnects terminals (terminal output is not stored). The list comes 50 at a time (`&limit=&offset=`,
  `useSessions`), the next page when its end scrolls into view; the search runs on the server over
  all sessions. Rows stand under Today / Yesterday / Last 7 days / Older, by the device's clock.
- **The arrangement is stored with the session** (`AgentSession.layout`, the frontend's own JSON,
  `LayoutData` in `lib/layouts.ts`: `{hosts, panes, layout}`, ≤64 KiB; for the session only the
  tree in `layout` matters, the panes are the session's own list). `useSyncLayout` PATCHes it 1 s
  after the tab was last rearranged and when the tab closes. A device takes it when it first
  shows the tab (`useFollowBackend` in `session-tab.tsx`); after that its own changes are the
  ones saved, so a rearrangement made on another device shows after a reload (the last writer
  wins). `resumeSession` (`lib/sessions.ts`) opens a session from the history with its panes.

## Bookmarks

The left part of the top bar (`workspace/bookmarks-bar.tsx`, in `TopBar`): names of sites, as in a
browser; a click opens one in a new browser tab. The sidebar's header, the top
bar and the tab bar are each one row (`h-8`). The "…" after the last name opens the dialog that
edits the whole list: a name and an address per row, a row is dragged by its grip (`SortableRow` in `components/sortable-row.tsx`, also the rows of a host's web links;
`@atlaskit/pragmatic-drag-and-drop`), "Add bookmark" adds one; Save drops rows with no address,
adds `https://` to an address typed without a scheme and names a nameless row by its address.

The list is `Preferences.data["bookmarks"]` (`apps/inventory/models.py`: one row for the
installation, a JSON object with one key per interface feature), `[{"name", "url"}]` in its order.
`GET /api/inventory/bookmarks/` returns it, `PUT` replaces it as a whole; an address must be
http(s) (`serializers.web_url`, shared with the hosts' web links). Test:
`tests/test_inventory_editing.py`.
