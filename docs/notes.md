# Notes

Details moved out of `AGENTS.md` (read when working in this area).

The operator's notebook: notes, runbooks, scripts, any files, worked like the explorer of VS Code.
- Backend `apps/notes` (no models): `store.Store()` is the notes folder,
  `SHELLPAIR_NOTES_DIR` itself (0700; `./notes` in compose, git-ignored). Every path goes through
  `Store.resolve` (no absolute paths, no `..`, no symlink out). Anything can be stored; text up to
  `MAX_TEXT_BYTES` (2 MiB, valid UTF-8) is edited, images and PDF are shown, the rest is downloaded.
  `store.hidden(path)` is the one rule for what the agent and its search must not see: a name in
  the path that starts with a dot. `Store.ensure` (every request) also makes `FOLDERS`, empty: the agent's (`agent/plan`,
  `agent/runbooks`, `agent/mcp`, `agent/skills`, `agent/groups`) and the operator's snippets
  (`snippets`, `SNIPPETS_DIR`, see "Snippets" in `docs/workspace.md`): the operator sees where
  the files go; a deleted one comes back. It also writes the READMEs that tell
  the operator what the folders are for (`store.READMES`, texts in `apps/notes/readme/`):
  `README.md` and `agent/README.md`, only while `agent/README.md` is missing, never replacing a file,
  so a deleted root README stays deleted and an edited one is kept (a new text of ours does not
  reach an existing install). `snippets/README.md` (`store.FOLDER_READMES`) is written when its
  folder is made (a deleted folder comes back with it; a deleted README alone stays deleted),
  and the snippets pane does not show it as a button. `Store._seed_snippets` (in `ensure`) copies the ready set
  `apps/notes/seed/snippets/` into `snippets/` while it holds no file but its README: a new install, and an
  update of one that never had snippets (the first request after it). Files are made with `x`, never replacing;
  one snippet of the operator's own stops it, but deleting them all brings the set back. Folder names are the
  tabs of the pane, so they are short Title Case words; file names are lower-case with hyphens (the button
  is the name without `.sh`). `Store.search(query, include_hidden)` finds notes by name and
  by a line of text (case ignored, text up to 2 MiB): the names by a walk in Python, the lines by
  ripgrep (in the backend image; without `--hidden` it skips dot names, which is the agent's
  rule), with a plain read of every file as the fallback where `rg` is not installed. No index;
  one would go behind this one function.
- API `/api/notes/`: `tree/`, `file/?path=` (GET = `{content | null, revision, size, inline}`, PUT
  `{path, content, revision}`: "" = create, never replace; stale = 409 with the current state;
  omitted = overwrite; DELETE is recursive), `raw/?path=` (download; `inline=1` only for raster
  images and PDF, never SVG / HTML), `upload/?path=<folder>` (multipart, 409 `exists` until
  `overwrite=1`), `folder/`, `move/` (`{from, to}`, never replaces), `search/?q=` (hidden notes included: it is
  the operator's own search; `&under=<folder>` keeps it to one folder, for the snippets pane; the box on top of `NotesPanel` shows the result in place of the
  tree). Tests: `tests/test_notes.py`.
- There is no version history: the notes are plain files, autosaved, with no git, commits, reverts or
  usage display. (Folders from the time there was one may still hold a `.git`; it is an ordinary
  hidden folder now, delete it from the tree to free the space.)
- UI: `components/notes/notes-panel.tsx` in the sidebar reuses `settings/workspace-tree.tsx`
  (F2, Delete, drag into folders, new file / folder typed in place; files dropped from the
  desktop are uploaded into the selected folder). The **Notes / Snippets / Agent** switch in its
  header (`notesScope` in the workspace store, so the snippets pane's "Edit" can turn it) is a
  filter over the one folder, not a second root: "Agent" shows only the top folder `agent/` (the
  agent's own files, `AGENT_DIR`), "Snippets" only `snippets/`, "Notes" everything else; the
  search results are filtered the same way, and with nothing selected (or a row chosen under
  another scope) a new file, an upload or a row dropped on the empty space goes to that top
  folder. Paths, the API and the agent's tools know nothing of it. A click on a file shows the tab that has it open, else opens
  a new tab with the note as its one pane (`useSessionTabs().openNoteTab`; pane id `note:<path>`;
  dragged onto a tab it becomes a pane there): `NoteView` in
  `components/notes/note-editor.tsx`, the same `@pierre/diffs` editor. **It saves itself**
  `AUTOSAVE_MS` (0.5 s) after the last keystroke and when the tab closes (Ctrl+S saves at once),
  with the revision guard: a file changed meanwhile is a conflict (Reload / Overwrite), and a
  change that arrives while nothing is unsaved is just shown. Saves are queued in the editor's
  `ctl` ref, not in React state. The tree settles open editors first: `flushNotes` before a
  rename or move (the tabs then follow, `moveNotes`), `discardNotes` before a delete.
- **Quick note** (the button in the top bar; `useQuickNote` in
  `lib/notes.ts`): opens a **draft**, like a new file in a text editor: an empty
  `.drafts/YYYY-MM-DD_HH-MM-SS.txt` (the device's clock; `DRAFTS_DIR`, `isDraft`) in a note tab,
  the cursor in the editor (`focusOnOpen`, `autoFocus` of `WorkspaceEditor`). It autosaves into
  that file like any note (nothing is lost on a reload) but is hidden from the agent (a dot name: `panes.secret` keeps its pane in `hidden_panes` from the
  start, refuses to show it again or give it, and `visible`/`given` skip it).
  Its header says "Draft" and has **Save as…** (`SaveAsDialog` in `note-editor.tsx`: a folder of the tree, dot names left out, and a name;
  `flushNotes`,
  `move`, `notesMoved`), after which it is an ordinary note. Closing the last place a draft is
  open (its pane: `closePaneAsked`; its tab: `requestCloseTab`; both `settleDrafts` in
  `lib/panes.ts`) deletes it when empty and asks before deleting one with text (the app's dialog, `askConfirm`). A tab closed from
  the "agent is working" question keeps its drafts in `.drafts/`, where the tree shows them.
  `.txt`, because markdown opens in Preview.
- **A note as a pane**: a file dragged from the notes tree onto a session tab opens there as a
  tile (`NotePane` in `session/terminals.tsx`, the same `NoteView`; leaves `note:<path>` in the
  layout, `SessionTab.notes`; `tilesOf(tab)` = terminals + notes is what `reconcile` gets). The
  tree drags natively (not pragmatic-drag-and-drop): `NotesPanel` adds the path under the
  `NOTE_DRAG` type on `dragstart`, and `Pane` / the tab area take it with plain `onDragOver` /
  `onDrop` (same sides and edges as a host). A note can be open in several places (its tab, panes of any
  session tab; a click in the tree opens its tab, a drag adds a pane). The first editor opened
  takes typing and autosaves; the others are **read-only copies** ("Read only" in the header) that
  follow it (a save puts the text into the query cache, `qc.setQueryData`). **Edit** on a copy
  makes it the editor (`takeOver`: `flushNotes` first, then the order in `holders` changes); when the
  editor closes, the next one in `holders` takes over. Only the editor is in `live`, so `flushNotes` and
  friends reach it alone. `openRestored` (the Agent button, resuming a session) still
  takes the note out of its other places. Renames and deletes follow into the
  panes (`moveNotes`, `closeNotes`); closing a note's tab (`closeNotes(path, true)`) leaves its panes. The header
  of every note (`NoteView`) has **Download** and **Delete** (asks first, then as a delete in the tree:
  `discardNotes`, `notesDeleted`). A click on a note in the tree goes to the tab that has the note
  alone, or opens one (`openNoteTab`): a note open next to other panes still gets its own tab. The header of a note tab has an **Agent** button
  (`openNoteAgentTab` in `lib/sessions.ts`): a new session without hosts whose tab has the note
  as a pane and the chat beside it; the note is attached to the first message (`attachOnOpen` in
  `lib/notes.ts`), so the agent has it, hidden or not. SFTP file tabs have no such button.
- **The agent** works in the same folder (`apps/agent/sandbox.py`, once a separate sandbox under
  the workspace: now the user's notes with `hidden` enforced in its `resolve`, list and search).
  Tools in `files_tools.py`: `notes_list`, `notes_read` (256 KiB), `notes_search`, `notes_write`
  (1 MiB, `overwrite`), `notes_patch` (`textedit`, refused when the file changed meanwhile),
  `notes_move`, `notes_delete`; `get_file` / `put_file` copy between a host and the notes
  (`notes_path`; a download lands in `agent/` unless told otherwise, a dot name loses its dot
  so the agent can still see it). When one of these calls finishes, `SessionChat` invalidates the
  `["notes"]` queries: the tree and the open editors read again (an editor takes the new
  text unless it has unsaved text, which meets the usual conflict at its save). A note deleted
  meanwhile (404 on that re-read) stays open as a "gone" note: path struck through, "Deleted", read-only,
  nothing is saved (so it does not come back by itself), download button off. No approvals on notes: `backend/memory/operator-notes.md` tells the
  agent these are the operator's files (delete or overwrite only when asked, its own files go
  under `agent/`). The rules name the subfolders: `agent/plan/<date>-<name>.md` (a plan written as a
  document), `agent/runbooks/<name>.md` (see "Runbooks" in `agent.md`), `agent/mcp/<server>.md`,
  `agent/skills/<name>.md`, `agent/groups/<group id>/`. The per-file limit (`SHELLPAIR_FILES_MAX_BYTES`) bounds what the agent adds; the
  folder as a whole has no quota. Old conversations still show their `sandbox_*` calls.
- **What is open in the tab is told to the agent** (`tooling.tab_instructions`, read from
  `AgentSession.panes` when a run starts; a `snapshot`, so the prompt cache holds within the run):
  the open notes, files of hosts and terminals, and the notes and files given to it without
  being open. Only names and paths: the agent reads a text with
  `notes_read` / `read_file` when the task is about it. It can open a pane itself with
  `open_in_tab` (a note it wrote, a file, a terminal).
- **A note may be open in several tabs and on several devices.** In one browser the first editor
  types and the others follow it (`holders` in `note-editor.tsx`, "Edit" takes over). Across
  devices and for the agent's edits: a tab that comes to the front, and the window on focus,
  read the note again; text that is not saved is kept and meets the revision conflict at its save.
- **A note dropped on the composer** is given to the agent without being opened
  (`AgentSession.attached`, see `docs/workspace.md`, "Giving things to the agent"): its chip
  appears above the field and `tooling.tab_instructions` lists it under "The operator gave you
  these" (the path only: the agent reads it with `notes_read`). The field itself holds only what
  the operator types or pastes. Messages sent before this carried the note's text in
  `<attached-note path="…">` blocks; `splitAttachedNotes` still shows those as chips in the thread.
