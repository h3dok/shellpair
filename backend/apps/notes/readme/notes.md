# Your notes

Notes, runbooks, scripts and any other files. They are kept on the ShellPair server, so every
device sees the same ones.

- These files are permanent: upgrading ShellPair does not touch them.
- The agent works in this folder too: it can read, change and delete your files.
- A name that starts with a dot (`.private/`, `.env`) is hidden from the agent.
- Files save themselves. There is no version history: what is deleted is gone.
- Drag a file onto a tab to open it next to a terminal, or onto the chat field to give it to the
  agent.
- Drop files from your computer here to upload them.
- Select a row in the tree: **F2** renames it, **Delete** deletes it (an open note also has a
  Delete button in its header). Drag a row onto a folder to move it.
- The **Note** button in the tab bar opens a draft: type, then **Save as…** in its header makes it a
  file here, which then saves itself. Closing an empty draft drops it; one with text asks first.
  Drafts live in `.drafts/` until then.
- Commands and scripts in `snippets/`, under **Snippets** above the tree, are buttons that type
  them into a terminal (see `snippets/README.md`).
- The agent's own files are in `agent/`, under **Agent** above the tree.

You can edit or delete this file.
