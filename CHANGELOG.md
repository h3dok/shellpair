# Changelog

What a new version changes for the person who uses it. The section of a version is the text of its
GitHub release.

## Unreleased

- A host or a folder with everything inside can be moved to another group: "Move to group" in its "⋯"
  menu.

## v0.1.6

- A terminal shows the load of its host in the top right corner: CPU, memory and load average
  (Linux hosts). CPU and memory turn yellow from 70% and red from 90%.

## v0.1.5

- Fixed: `install.sh` stopped after its questions when your user is not in the `docker` group. It and
  `upgrade.sh` now go on with `sudo`.

## v0.1.4

- New look: the panes are tiles on a graphite canvas. You are amber, the agent is mint, and the logo
  is the two cursors side by side.
- A tab shows whose turn it is: a blinking mint cursor while the agent works, an amber one while it
  waits for your answer. The terminal cursor turns mint while a command of the agent runs.
- On a touch screen the console button of a host in the sidebar is always visible.
- Updates are at the bottom of the sidebar, beside your name, with a button that checks for a new
  version right away.
- `install.sh` ends with a link to create your user in the browser, or creates it in the console if you
  prefer.
- Fixed: at some browser zoom levels every name in the file trees was cut with dots.
- The agent answers shorter: the cause first, then only what you have to decide. Only while its memory
  was never changed; otherwise put the new line from the default text into it yourself.

## v0.1.3

- Fixed: the images of a release could fail to upload, which left the release unfinished.

## v0.1.2

- Install and update from ready images for amd64 and arm64: no git and no local build on the server.

## v0.1.1

- One pane at a time: a tab can show a single pane, picked from a list. A phone always works this way.
- On a phone the controls of a tab have a row of their own, and fields use the app's text size.
- "My keys" can create a new SSH key.
- Fixed: the page could miss the end of an update.

## v0.1.0

- The first public version.
