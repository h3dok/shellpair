# Files (SFTP)

Details moved out of `AGENTS.md` (read when working in this area).

- The **SFTP** button in a terminal's header opens a file browser on that host (`components/sftp/`):
  a pane like a terminal (see `workspace.md`), one more with every click (`files:<host>`,
  `files:<host>:<n>`, `SessionTab.browsers`), closed by its own header. A new one is a column of the
  tab, left of the agent chat. The host picked in a window is not stored: after a reload it shows
  the host it was opened for.
  The pane header (all of it the drag handle, like the terminals' and the chat's) has the "SFTP"
  label, a button that opens a **second panel** on another host of the session (commander view) and
  close. `SftpPanel` holds the hosts and shows one or two `HostFiles` side by side (equal width until the border between them is dragged, or moved with the arrow keys; the share is not stored);
  the panels are alike, none is "the second": closing either (the last button of its action bar,
  with two panels only) keeps the other. Each has its own action bar (ending with Refresh, the
  editor switch and close), then a flat host select in the look of a tree row (the other panel's
  host is not offered), then the tree. The tree always starts at the root `/` of the host (the
  login folder is one of its folders): there is no home button, path box or `..` row. A
  panel keeps its host until another is picked (it does not follow the terminals). With two
  panels the editor of a panel that is new starts closed (the one that was open keeps its editor): a click on a file opens it by itself in a panel at least `AUTO_EDITOR_MIN` (560px) wide, unless the operator hid it with its switch (which opens it in any panel), and
  each action bar has "Copy to <other host>": the selected file or folder goes to the other
  panel's folder (its selected folder, or the folder of its selected file, or its top) through
  `POST /api/sftp/transfer/`; existing files ask before they are replaced. **A click on a
  file opens it in an editor to the right of the tree** (`InlineEditor` in `sftp-panel.tsx`:
  `useFileEditor` + `FileEditorBody` with `pierre`, i.e. the `@pierre/diffs` editor of the
  notes and Settings → Memory; its header has the path, "open in a tab" and Save; the border between tree and
  editor is dragged, the tree's width is `sftpTreeWidth` in the workspace store, 256px until then). The switch hides the editor (it
  keeps its file and unsaved text; while hidden a click only selects), and the first button of
  the action bar hides the tree the same way (it stays mounted; hiding one shows the other); another file with unsaved
  text in the editor asks first.
  Folder tree over the session's hosts and the hosts of its open terminals (a host removed from the session keeps its terminal and its files; `components/sftp/sftp-tree.tsx`, `@pierre/trees` like the
  notes tree; its paths are relative to the folder shown, a folder's content is read
  when it is opened: `model.subscribe` sees the expansion, the listings are kept in a map and
  `sync` patches the tree from them), download, upload (button, or drop files on the panel or on a row: a folder takes them, a
  file's folder; an existing name asks before overwriting). The panel is for the human; the agent
  has its own file tools (see `agent.md`).
- The whole file system is browsable (with the credential's permissions): the tree starts at the
  root. Symlinks show as
  what they point to (folder or file). Keys as in VS Code: **F2** renames the row, **Delete** asks
  to delete it, rows are **dragged** into folders (a rename or a drop is done in the tree first,
  asked of the host with the `move` call, and put back with the reason when the host refuses; the
  listings are shifted at once and read again after), **Enter** or a double click on a file opens
  it in a tab. Click selects a row; the action bar (upload, download, new folder (typed in place),
  open in a tab, copy, copy to the other host, delete, refresh, editor switch) works on the selection (uploads and new folders go
  to the selected folder / the folder of the selected file). The size is the row decoration.
  There is no modal viewer: a file is looked at in the editor next to the tree or in a tab of its
  own. The limit is `sftp.PREVIEW_LIMIT` (8 MiB, `OPEN_LIMIT` in `lib/sftp.ts`): a bigger file is not
  opened at all (a click, Enter, double click or "open in a tab" says so in the status line, the size
  comes from the listing; download it); the server still cuts text at it; responses carry `limit`. The inline editor and the file tab are two frames around the same
  thing, `file-editor.tsx` (`useFileEditor` + `FileEditorBody`): both view and edit, with the
  save rules described below.
- **File panes** (`components/sftp/file-tab.tsx`, `FilePane` in `session/terminals.tsx`): a file of
  a host is a pane of a tab (id `file:<host>:<path>`, `fileLeaf` in the workspace store; its host
  joins the session's hosts). "Open in a tab" in the file browser makes a new tab with that pane
  (`useSessionTabs().openFileTab`), and a row dragged out of the browser's tree onto any tab opens
  it there (`FILE_DRAG`, set by `sftp-tree.tsx`). The same file may be open in several tabs; each
  copy has its own text and the revision guard on save. Text is edited in the same editor as in the Files pane and the notes
  (`settings/workspace-editor.tsx`, `@pierre/diffs`; there is no CodeMirror any more) and saved with the
  button or Ctrl+S (only valid UTF-8 shown in full: `editable`, anything else is read-only).
  `.md` / `.markdown` / `.mdx` files have an Edit / Preview switch in the header (`MarkdownToggle`,
  `settings/markdown-toggle.tsx`, next to the other header buttons; the frame keeps the mode: `useFileEditor`
  here, `NoteView` for notes) and `WorkspaceEditor` takes it as `mode` (a markdown file opens in Preview): Preview is the chat's `Markdown`
  (code, math, ```mermaid blocks as diagrams, mermaid and its colours: `chat/mermaid-config.ts`) of the current text, unsaved edits included; not stored. The file is read once (`useFile`, a query key outside
  `sftpKey`, so refreshing the tree never swaps the text under an edit). `read` returns a
  `revision` (hash of the content) and `write` takes it back: a file that changed on the host
  since is a 409 and the tab offers Reload or Overwrite (a write without `revision`). Unsaved
  text: a dot on the tab (`dirtyFiles`), a question when the tab is closed, `beforeunload`.
- Backend `apps/terminals/sftp.py` + `sftp_views.py`, `/api/sftp/hosts/<id>/{list,read,download,upload}/` (+ JSON POSTs `mkdir`, `delete`, `move`, `copy`, `write`; move/copy/mkdir never replace an existing path, delete is recursive and does not follow links)
  and `POST /api/sftp/transfer/` (`{src_host, dst_host, paths, dst_dir, overwrite}`: between two hosts of the
  user, the same core as the agent's `transfer`; 409 `exists` until `overwrite`, 413 over the size limit,
  200 with `ok` / `error` / counts, a partial copy is reported not rolled back)
  (plain async Django views, `?path=` absolute remote path, login required). Each request opens a
  short-lived SFTP channel on the host's shared SSH connection (`hub.lease`: while it is held, closing the host's last terminal does not close the connection), so it runs with
  the credential's permissions. Downloads stream (`<a href>` straight to the API, no JS buffering);
  inline display is only for raster images (no SVG: it would run scripts on our origin).
  Uploads are multipart, written under the last path component of the file name only.
- `tests/test_sftp.py` serves a temp dir from an in-process asyncssh SFTP server, no docker needed.

