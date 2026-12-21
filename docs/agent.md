# Agent

Details moved out of `AGENTS.md` (read when working in this area).

- `apps/agent/agent.py` + `tooling.py` — the Pydantic AI agent: instructions (`backend/memory/`, see below, the memory `AGENTS.md`,
  selected hosts), tools (`list_hosts`, `request_host`, `run_command`, `read_terminal`, `wait`,
  `update_host_notes`, `update_group_description`, and the ones below), no approval of commands (a person cannot judge a long shell line; on a host with `Host.production` the prompt says PRODUCTION and the rules make the agent ask in plain words before a change: the model's judgment, not a guard in code). Every tool call is
  written to `ToolCallAudit` (not the provider-run web tools; MCP calls as `mcp:<server>:<tool>`). `agent.py`
  only registers each capability (`files_tools.register`, `web.register`, `plan.register`, last);
  `runs._capabilities` adds the web capabilities and the MCP toolsets to every run.
- `apps/agent/views.py` — `POST /api/agent/chat/` starts a run and streams the Vercel AI data-stream
  protocol (`VercelAIAdapter`, sdk_version 7) for an existing session (`id` = session id, hosts come
  from the DB); see "The agent run is the backend's". `/api/agent/sessions/` is the CRUD/search API.
- **Everything we tell the agent is a file in `backend/memory/`**, read by `memory.rule(name)` on
  every use (an edit needs no restart; in git and in the image, not mounted, so only a deploy
  changes them): `instructions.md` (the rules), `host-notes.md`, `groups.md`, `operator-notes.md`, `web.md`,
  `network.md`, `plan.md`, `mcp.md` (the rule of each capability, each an instruction of its own) and
  `compaction.md` (the summarization prompt). Tool descriptions stay with the tools (docstrings).
  Write a text for the model there, not in a Python string. Say a thing once: a docstring says
  how to call the tool and what comes back, the rules say when to use it and what not to do, and
  neither retells the other (both are sent with every request).
  The texts are kept to the minimum on purpose: add a line when the agent got something wrong
  without it, not in advance.
- **The agent's rules are code** (`memory/instructions.md`, read by `tooling.base_instructions`):
  who it is, how the tools behave, how to work, network equipment, moving data, warnings, how to
  keep its memory (host notes are wholly in `host-notes.md`). How to answer the operator (language, length, when to ask) is not there: those lines are the first entries of the shipped standing notes (`memory/standing-notes.md`), where the operator sees and changes them. The operator does not see or edit
  them and the agent cannot rewrite them. `AGENTS.md` is only the **standing notes**
  (the agent's memory: the operator, the environment and preferences); it is appended to the rules
  inside `<standing-notes>` and the rules say its entries do not override them. Change the agent's
  behaviour in `instructions.md`, not in `AGENTS.md`. Three rules follow them as instructions of their
  own (`agent.py`): `memory/host-notes.md`, `memory/groups.md` and `memory/operator-notes.md`. (`archive/workspace-2026-11-24/` is the
  old workspace as it was, with its `skills/` runbooks: four of them are now the skills below.)
- **Skills** (`apps/agent/skills.py`, `backend/memory/skills/<name>.md`): what we know about working on
  one kind of equipment (Junos, Dell OS10), too long for every prompt. Each file is a deferred
  capability `skill_<name>`: the prompt carries only its `description:` line (the file's head,
  keep it under 200 characters), the text comes with the `load_capability` return, in the
  history, so the cached instructions do not change. The files are ours like the rules: changed in
  git, shipped by a deploy, the agent cannot rewrite them. What it learns on top it writes to
  `agent/skills/<name>.md` in the notes (`memory/skills.md`, appended to every skill); fold what
  proved true into the file by hand. A procedure of one network (a cutover, a migration) is not
  a skill: it is a runbook. Tests: `tests/test_skills.py`.
- **Runbooks** (`apps/agent/runbooks.py`): procedures the operator calls by name in the chat,
  `/install-docker on web-01`. A runbook is a markdown file, `# Title` and under it one line on
  what it does (both are what the menu shows); the command is the file name (`[a-z0-9-]`, other
  names are not runbooks). Two places, read together on every use:
  - ours, `backend/memory/runbooks/<group>/`, only in subfolders: each is a group of the menu
    (`built-in` for what needs nothing but a host), its `group.toml` has
    `label` and, for a group that drives an external system, `mcp = "<server name>"`. The name is
    the contract: the runbooks call `mcp_<name>_<tool>`, so the operator's MCP server must carry
    it (NetBox, Zabbix and the like are one more folder each, no code; there is none yet). `hidden = true`
    switches a group off: not in the menu, and its `/name` is plain text.
    `built-in/new-runbook.md` is the text that tells the agent how to write a runbook: there is
    no other code behind `/new-runbook`.
  - the operator's, `agent/runbooks/` in the notes (the agent writes them on `/new-runbook`);
    a subfolder is a group, the rest is "Yours". A file of theirs replaces ours of the same name.
    Ours are not copied into the notes and are not shown in the tree.
  Nothing about runbooks is in the prompt. `runbooks.expand` (called where the message gets its
  `<sent>`: `runs._stamped`, and for steered messages) puts the called runbook after the
  operator's text as `<runbook name="…">`, with `memory/runbook.md` in front; a runbook whose
  MCP server is not connected is replaced by `memory/runbook-unavailable.md`. The block is part
  of the stored message (the prompt cache holds) and is cut wherever the message is shown
  (`runbooks.typed` in `runs._unstamped`, `splitAttachedNotes` in the frontend). A `/word` that
  is no runbook is plain text. `GET /api/agent/runbooks/` = `{groups: [{label, mcp, connected,
  runbooks: [{name, title, description}]}]}` in the menu's order: ours without a server, ours
  with one, the operator's.
  UI: `components/chat/runbook-menu.tsx` (`useRunbookMenu` + `RunbookMenu`, shadcn `Command`
  drawn above the field, which keeps the focus and passes it the keys): open while the text is
  `/` and letters with no space yet, filtered by name, title, description and group; Enter or
  Tab puts `/name ` into the field, Esc closes. A group that is not connected is shown muted with
  "not connected" and a pick opens Settings instead. Tests: `tests/test_runbooks.py`.
- **Hosts and groups** (`tooling.py`). The prompt (`hosts_instructions`) has the attached hosts with
  their address, login user and notes and, under "Their groups", the groups of those hosts with their descriptions.
  The group the tab was opened in (`AgentSession.group`) is not told to the agent: it is whatever the
  sidebar showed then, often not the one the operator works in.
  `list_hosts` answers with the hosts of the groups of the attached hosts (`load_group_hosts`), whatever is attached (group, path in
  the tree, `attached`, and `online` / `last_seen` from a probe of their SSH ports made for the
  call, see `inventory.md`), without address, login or notes (those come with the host): it is how the agent sees the other
  hosts of those groups, on demand. It never sees another group, its hosts or its description: for a
  task across groups the operator adds a host of the other group to the tab, and that group joins.
  `request_host(host_id, reason)` attaches one of them (a host of another group is refused as not existing) to the session and always needs the operator's approval (`ApprovalRequired`; asked as a
  plain question above the composer, `ToolConfirm` in `chat/tool-call.tsx`); approved, it adds the host to `AgentSession.hosts` and to the run's
  `deps.host_ids`, answers with the host's line and notes, and tells the browsers
  (`{"type": "hosts"}` in `live.py`, the tab reads the session again). `update_group_description(group_id, text)` rewrites
  `Group.description` whole (`""` clears it; `GROUP_DESCRIPTION_MAX_CHARS`, 2000), only for a group
  of an attached host; the operator edits the same field in the group dialog. What belongs there
  is `memory/groups.md`: short, and anything large is a note under `agent/groups/<group id>/` with its path in the
  description. Tests: `tests/test_groups.py`.
- **Questions to the operator** (`ask_user(questions)`, each `{question, options, multiple}`, an
  option `{label, description}`;
  `tooling.ask_user`): one card above the composer, where the plan is (`ToolQuestion` in
  `chat/tool-call.tsx`, put there by `SessionChat` for every pending `ask_user` call of the last
  message), while the conversation shows "Waiting for your answers" in its place. The card
  shows a question at a time: a header with the question's number and arrows, its options as
  rows (a radio button for one answer, a checkbox for several with `multiple`; an option's
  description under its label), one more row for an answer of their own, Back / Next, and Send on
  the last one. Next reads Skip while the question has no answer. Picking a radio button goes
  on to the next question. A single question with two options (not `multiple`, no descriptions) is the
  short form: the question and the two answers as buttons, the first the
  main one, sent on the click. Every question has at least two options (the call
  is refused otherwise), and the operator may leave one without an answer. It is an approval
  like the others: the run ends `waiting`, and Send answers it as approved with the answers (a
  JSON list in the order of the questions; a list inside it for `multiple`, `""` for none) as
  the approval's `reason`; `runs._answers` hands that text to the tool as
  `ctx.tool_call_metadata["answer"]` and the tool returns `{answers: [{question, answer}]}`.
  A chat message instead skips the questions: the call is denied like any pending approval,
  the agent is told to drop them, and the row reads "Skipped the questions". The prompt
  (`memory/instructions.md`) makes it the way to ask, all questions in one call. Test:
  `tests/test_runs.py`.
- **Suggested replies** (`suggest_replies(replies)`, `tooling.ReplySuggestions`): 1-3 replies (the prompt asks for 2
  as a rule) of up to 80 characters that the operator sends with a click, shown under the answer. It is an
  *output tool* of the agent (`ToolOutput` in `agent.py`, next to `str` and `DeferredToolRequests`),
  not an ordinary tool: called after the text of an answer it ends the run in the same request. An
  ordinary tool would cost one more request just to hear "done", and the model cannot end its turn
  empty (the output type does not allow it). It is never meant to share a response with other
  calls (they would be skipped). Refused (too many, blank) the model is asked again, and so it
  is when its response has no text: the buttons may not stand in for the answer (the thinking is
  hidden, so the operator would see a question nobody asked; `_replies_follow_an_answer`, an
  output validator in `agent.py`). `ui_messages`
  keep the call as the model sent it, a refused attempt looks the same, so the chat
  (`suggestedReplies` in `session-chat.tsx`) takes it only as the *last part* of the last message,
  trims and caps it, shows it as a row of `Suggestion` buttons (`ui/suggestion.tsx`, the shadcn
  AI Elements block) above the composer while the agent is idle, and leaves it out of the
  conversation (`toBlocks`). A click sends the text like a typed message, which also removes the
  row; they come back after a reload while that answer is the last. `memory/instructions.md` tells
  when to offer them; `ask_user` stays for a decision the agent needs before it goes on. Tests:
  `tests/test_agent.py`.
- **Memory** (`apps/agent/memory.py`): one file, `AGENTS.md` in `SHELLPAIR_WORKSPACE_DIR` (the `workspace/`
  folder, mounted in docker; nothing else is in it and the agent has no file area of its own: its
  files are the operator's notes, `notes_*`). Text only, 64 KiB, writes are atomic, a `revision`
  (mtime) guards concurrent edits. The text is read on every run into the prompt, so there is no
  read tool. The agent changes it with `memory_patch` (exact unique `old`→`new` edits, all or
  nothing; `apps/agent/textedit.py` is shared with the host `patch_file`; an empty memory takes one
  edit with `old: ""`), without approval: the chat row shows the edits. Until the first change there is
  no file and `memory.read` answers with the text we ship, `backend/memory/standing-notes.md`; the file
  itself is the operator's data and not in git, so an upgrade never meets it. The operator edits the same file in
  Settings → **Agent** under the API key (`settings/memory-editor.tsx` around
  `settings/workspace-editor.tsx`: `@pierre/diffs` in edit mode (`File` + `EditProvider`, loaded
  lazily); it saves itself `AUTOSAVE_MS` (0.5 s, in `lazy-workspace-editor.tsx`, shared with the
  notes) after the last keystroke and when Settings closes (no Save button); it takes its text
  once, so a reload or a newer version of the file remounts it with a new `key`; the
  notes and the SFTP file tabs use the same component, `readOnly` for text that cannot be saved).
  `lib/agent-files.ts` `useMemory` reads it once per visit to Settings (`staleTime: Infinity`,
  `gcTime: 0`), so the draft's revision is the one the text came with: a save after the agent
  changed the file meanwhile is a 409 (`PUT /api/agent/memory/` `{content, revision}`, `revision: ""`
  = the file must not exist yet; `GET` returns `{content, revision, max_bytes}`;
  `apps/agent/memory_views.py`) and the editor offers Overwrite or Load the new version. There is one
  memory per installation.
- **The agent run is the backend's** (`apps/agent/runs.py`, `conversation_store.py`, `views.py`). The
  conversation is a log of model messages (`ConversationEntry`, Pydantic AI's `ConversationStore`
  on the session row); a browser never sends history, only its new turn (`messages.slice(-1)`: a
  message, or the assistant message carrying the answers to its approvals).
  - `POST /api/agent/chat/` starts a run: an asyncio task of the backend process (`runs.start`,
    registry in memory) whose stream is kept in a buffer. Closing the connection does not stop it.
    `GET /api/agent/chat/<id>/stream/` is the AI SDK's `resumeStream`: the buffer from its
    beginning, then live; 204 when no run is going. 409 `busy` while a run of the session goes on.
  - `AgentSession.run_state`: `idle`, `running`, `waiting` (the run ENDED with an approval request
    stored, for as long as it takes and across restarts; the answer starts the next run),
    `interrupted` (it failed, or the process stopped in the middle; `run_error` says why).
  - Before each model request the run's new messages go to `AgentSession.wip`; a run that ends
    without being stored keeps that much (`runs._recover`). Rows left `running` by a previous
    process are recovered once per process (`runs.sweep`, called by the session API, the chat
    and the session WebSocket). The operator tells the agent to continue.
  - `POST /api/agent/sessions/<id>/stop/` cancels the run and keeps what it did; a command in
    progress gets Ctrl-C (`shell.py`).
  - `AgentSession.ui_messages` is derived from the log when a run ends (`runs.ui_messages`: the
    dump has one assistant message per model response, the stream one per turn, so they are
    joined, with stable ids `a-<run id>`); the session GET adds the message of a run in progress.
    A run that continues an assistant message (after an approval) announces that message's id,
    and a device joining it first gets the chunks that build its stored part again
    (`Run.prefix`): the AI SDK starts the message afresh on a reconnect.
  - No limit on the number of model requests (`UsageLimits(request_limit=None)`): the default
    of 50 counts the whole stored conversation, so it would end every long session.
  - A web search or fetch (run by Anthropic) that the model called together with one of our
    tools gets its result at the start of the next response. The dump pairs a provider's call
    with a result of the same response only and would show the call as waiting for an approval:
    `runs.ui_messages` attaches the later result (or leaves the call without one), so it never
    asks. The browser also never treats a `providerExecuted` call as an approval.
  - A new message while an approval is pending denies it (`ToolDenied`; for `ask_user` the
    agent is told the questions were skipped and need nothing done, `runs.SKIPPED_QUESTIONS`).
    That call is in the previous answer, so its `tool-output-denied` chunk is kept out of the
    new answer's stream (the AI SDK fails on it) and the browser that sends the message marks
    the call denied itself (`send` in `session-chat.tsx`).
  - `WS /ws/sessions/<id>/` (`live.py`, `consumers.py`): `state` on connect, then `run(state)`,
    `queued(items)`, `panes(panes)`. `SessionChat` follows the backend: on `running` it loads the
    session and attaches to the stream (`join`), otherwise it reloads the conversation (`sync`)
    unless it is on the stream itself. Tests: `tests/test_runs.py`.
- **The agent's clock** (`runs.sent_now`, `runs._stamped`): the backend puts
  `<sent>2026-11-25 20:55 Wed, Europe/Warsaw (UTC+01:00)</sent>` before the text of every message of
  the operator (a chat message, one sent while the agent works, a follow-up), in the zone of
  `TIME_ZONE` (env, default `Europe/Warsaw`: the operator's zone, not the hosts'). The stamp is
  stored with the message, so the conversation reads the same on every request and the prompt
  cache holds; nothing time-dependent is in the system prompt. It is never shown:
  `runs.ui_messages` and the frontend (`splitAttachedNotes`) leave it out. The rules tell the agent
  it is its clock.
- **Messages sent while the agent works** (`runs.steer`, `AgentSession.queued`): the composer keeps
  its send button during a run. Text is POSTed to `/api/agent/sessions/<id>/steer/` (409 `idle`
  when no run is going: it is sent as an ordinary message) and waits on the session row; the
  run's `before_model_request` hook hands it to `ctx.enqueue`, so the agent reads it after the
  tool call in progress. The stream carries it as a `data-enqueued-messages` part, the stored
  conversation as a user message between two assistant messages. One that came too late for
  the run starts the next one on the backend (`runs._follow_up`); while an approval is pending
  it waits for the run that follows. A message with images is held in the browser and sent when
  the run ends.
- **Old tool results** (`apps/agent/history.py`, a `ProcessHistory` capability): the stored
  conversation keeps them whole; before a request
  `shorten_old_results` cuts the long strings (a command's stdout, a file's content; >8000 chars,
  head and tail 3000 each, with a marker) in tool results of every turn before the last user message;
  the turn being answered stays whole, so do the file reads (`KEEP_WHOLE`: `read_file`,
  `sandbox_read`: the agent edits from them), and the stored conversation is not touched. A result is thus
  shortened once, when its turn is over (the cached prefix changes once, then stays stable).
- **Repeated tool results** (`drop_repeated_tool_returns` in `history.py`, the other `ProcessHistory`):
  a run that ends on `suggest_replies` with no text before it stores the answer to that call
  ("Final result processed.") as its last message, and the next run copies it into its first
  request, so the stored conversation holds the result twice and the API refuses it ("each
  tool_use must have a single result"). The history sent to the model keeps the first answer to
  every call id; the stored conversation is not touched. Test: `tests/test_agent.py`.
- **Stream keepalive** (`apps/agent/sse.py`): `with_heartbeat` wraps the chat stream and sends an SSE comment
  (`: keepalive`, ignored by the AI SDK) every 15 s of silence, so the Next dev proxy (30 s idle timeout)
  does not cut a long generation, e.g. a big tool call being written.
- **Providers** (`apps/agent/providers.py`): Claude (`claude.py`), OpenAI (Responses API) and a server
  with an OpenAI-compatible API (`local`: Ollama without a key, a service like OpenRouter with one). The provider is the prefix of the model id (`openai:gpt-5.5`,
  `local:qwen3:8b`; a bare id is Claude), so a session can change it between messages. OpenAI is reached with a key or, as
  `chatgpt:<model>`, on the operator's ChatGPT plan (`chatgpt.py`, "Sign in with ChatGPT", an OpenAI preview):
  OpenAI returns the browser only to `127.0.0.1`, so the operator pastes that address into Settings. The refresh
  token is good for one use, so every chat shares one provider object; do not build a second one. Access is in
  `AgentSettings` (Settings → Models), nothing comes from the environment. OpenAI is asked not to store the
  responses (`store: false`). A model of the compatible server has no web tools, no compaction and no effort levels. Ollama
  cuts a prompt longer than its context window without an error, so `OLLAMA_CONTEXT_LENGTH` must be raised
  for the agent's instructions and tools to fit. Tests: `tests/test_providers.py`.
- **Prompt cache** (Claude; OpenAI caches by itself): `agent.py` sets `anthropic_cache` (a breakpoint that moves to the end of the conversation)
  and `anthropic_cache_tool_definitions`. Anthropic matches the prompt prefix exactly, so the system prompt must
  not change between the requests of one run: the parts the agent itself changes (host notes in
  `hosts_instructions`, the plan block) go through `tooling.snapshot` and are read once per run (what changed
  meanwhile is in the conversation). Do not add per-request values (time, counters) to the instructions. The
  context meter's "read from cache" shows whether it works; the lifetime is set to 1 hour (`'1h'` in `agent.py`; the default `True` is 5 minutes, a 1-hour write costs 2x instead of 1.25x).
- **Compaction** (`apps/agent/compaction.py`): the provider's server-side compaction
  (`AnthropicCompaction` / `OpenAICompaction`, added to every run by `runs._capabilities`; OpenAI's block is
  encrypted and takes no prompt of ours). A block means nothing to another provider: after a switch the whole
  conversation is sent. When a request's input passes
  `SHELLPAIR_COMPACT_TOKENS` (default 100000, `0` = off, API minimum 50000) the API summarizes the
  conversation with our own prompt (`memory/compaction.md`: hosts, changes made, current state, next step)
  and answers with a `compaction` block; later requests are billed only from that block on. The block
  streams to the chat as a `data-compaction` UI part, is stored in `ui_messages`, and comes back from
  the browser each turn (`VercelAIAdapter` rebuilds it), so the operator still sees the whole
  conversation (a "Context compacted" divider marks the point) while the model sees the summary. The
  next request after a compaction writes the prompt cache once. Tests: `tests/test_compaction.py`.
- **Host files** (`apps/agent/files_tools.py`, `file_policy.py`, SFTP helpers in `apps/terminals/sftp.py`):
  `read_file` (line window / byte offset, `revision`), `write_file`, `patch_file` (unique `old` strings, all or
  nothing) — atomic by temp file + `posix_rename` when the folder allows, else in place (`atomic: false`),
  backup in `~/.shellpair-backups/` on the host (`clean_backups` deletes them, all or older than N days; no approval card: the rules tell the agent to call it only when the operator asks), `expected_revision` guards against a concurrent change; they run
  with the login's permissions (no sudo, no SFTP on network gear: a clear error says so). The path is
  resolved with `realpath` before any check; sensitive paths (`file_policy`, extend with
  `SHELLPAIR_SENSITIVE_PATHS`) need approval to write and to read (reads go to the model provider). Approval is decided before anything changes (`NeedsApproval` →
  `ApprovalRequired`; a `ToolRefused` becomes a `ModelRetry`).
- **The user's notes as the agent's file area** (`apps/agent/sandbox.py`, see `notes.md`): per-file limit
  `SHELLPAIR_FILES_MAX_BYTES` (2 GiB), no quota; `get_file` /
  `put_file` / `notes_*`.
- **transfer** (`files_tools.py`; the copying itself is `apps/terminals/transfer.py` — `plan`, `run`, `pump` —
  shared with the file browser, which has no approvals: the agent adds the overwrite and sensitive-path
  rules around it): host → host through the backend, SFTP to SFTP, chunks of 256 KiB over an
  `asyncio.Queue(8)` (no disk, ~2 MiB in flight), temp file + rename, cleanup under `asyncio.shield`; the
  whole call is refused before copying when the total exceeds `SHELLPAIR_TRANSFER_MAX_BYTES` (512 MiB), with a
  pointer to the direct-key method in `memory/instructions.md` ("Moving data between servers"); `SHELLPAIR_TRANSFER_TIMEOUT` (1800 s) bounds a
  call. Overwriting and sensitive destinations need approval.
- **Plan** (`apps/agent/plan.py`): `AgentSession.plan` (JSON, read-only in the API). `update_plan` merges
  steps by id; `plan_checkpoint` always asks for approval, as a plain question above the composer like the agent's own questions (`ToolConfirm` in `chat/tool-call.tsx`: the step's text, the agent's `summary`, Not yet / Continue). The server enforces checkpoints: the flag cannot be
  removed, editing an approved step resets its approval, no step can start while an earlier checkpoint is
  unapproved. The plan block is the last part of the instructions (`memory/plan.md`: in code, not in
  `AGENTS.md`, which the agent may rewrite). A plan belongs to a task: when every step is done or skipped it is closed
  (`plan.closed`), leaves the prompt, and the next `update_plan` starts a new one. UI: `session/plan-strip.tsx` above the composer (a plain list, not collapsible;
  a closed plan goes away 5 s after its last mark, and the "Updated the plan" rows of the chat show the count at that point), fed by the
  last `update_plan` / `plan_checkpoint` result, falling back to `session.plan`.
- **Web** (`apps/agent/web.py`): the provider's `web_search` and `web_fetch` native tools, always on (Claude: 10 uses
  each per run; OpenAI has `web_search` only, a local model neither), no settings. When the key's organization has web search disabled the provider's error is
  rewritten into a clear chat message (`explain_errors`); nothing is stored.
- **Network checks** (`apps/agent/net_tools.py`): `ping`, `traceroute` (mtr), `dns_lookup` (dig),
  `port_scan`, `network_scan` (nmap, IPv4 /22 or smaller), `http_check`, `tls_check` (openssl). They
  run in the backend itself, so no host is needed and they see its WireGuard tunnels. Always on, no
  approval, each call audited. The model gives typed values, never a command line or a flag: our code
  builds the argument list (no shell), the program runs as `nobody` with an empty environment (the
  backend's secrets are in it). `SHELLPAIR_MCP_BLOCKED_NETWORKS` is refused here too: a name is
  resolved first and the program gets the checked address; `http_check` goes through
  `GuardedTransport`, redirects included. The programs are in `backend/Dockerfile`; only nmap's
  host discovery uses raw sockets (`CAP_NET_RAW` on the binary, so the container must keep it).
  Limits: `port_scan` is two steps (find open ports with 1 s probes and 500 at once, 60 s; then
  `-sV --version-light` on those only, 90 s (the full depth did not fit on a host that answers probes slowly); a step cut short still returns the ports found, `versions_timed_out`
  says the second did not finish), a scan or `traceroute` 120 s, `dns_lookup` 30 s, `http_check` and
  `tls_check` 20 s. Tests: `tests/test_net_tools.py`.
- **MCP** (`apps/agent/mcp_client.py`, model `MCPServer`, Settings → MCP servers, `/api/agent/mcp-servers/`
  plus `…/test/` and `…/<id>/test/`): HTTP / SSE servers only. Per run every enabled server is probed in
  parallel (an unreachable one is skipped and the agent is told) and wrapped as an `MCPToolset` prefixed
  `mcp_<name>_` (name `^[a-z0-9][a-z0-9_-]{0,19}$`) inside a **deferred `Capability`** (`id` = `mcp_<name>`,
  `defer_loading=True`): the prompt carries only a catalog line per server (the operator's one-line
  `description` plus the tool names), the tools reach the model after its `load_capability` call and
  stay loaded for the rest of the conversation (Pydantic AI derives that from the history, which
  survives the browser round trip; tests in `test_mcp.py`). This keeps a server's schemas (thousands of
  tokens) out of every request. The agent's notes on a server are a note of its own, `agent/mcp/<server>.md` in the operator's notes
  (`memory/mcp.md` tells it to read the file after loading the server and to record non-obvious behavior
  there; nothing server-specific is stored in the database). Max 40 tools, results cut at 32 KiB, server instructions never put in
  the prompt, everything is untrusted data (`memory/mcp.md`). Adding a server is the user's decision to trust
  it, so its calls run without per-call approval (each is audited). Each server has a page in Settings (state, tools it offers now via the
  `…/<id>/test/` endpoint, per-tool switches stored in `disabled_tools`: a tool turned off is not given to the agent).
  Headers are Fernet-encrypted and write-only (the API returns `[{name, has_value}]`). SSRF guard:
  `GuardedTransport` resolves the name at connect time and refuses `SHELLPAIR_MCP_BLOCKED_NETWORKS` (default
  link-local `169.254.0.0/16`, `fe80::/10`; private networks are allowed on purpose) and connects to the
  checked address.
- **Shared terminal** (`apps/terminals/shell.py`, `hub.agent_run`): a workspace tab's first terminal on a host
  (`hub.terminal(session_id, "<host id>")`: the tile and the agent ask for the same key and get the same shell,
  whoever opens it first; nobody has to be watching). The agent types its command into that PTY
  as the operator would, so `cd`, exports and a device's `configure` mode persist and everything is visible.
  `Shell` is the state machine (bytes in, bytes out, tested without SSH):
  - bash/zsh (`PROBE` on the exec channel tells which): right after the session opens `Shell.install` types one
    idempotent line that makes the shell print invisible OSC 133 marks (`A` prompt, `C` running, `D;status;cwd`
    done); its echo is swallowed and one fresh prompt is drawn over the old one. Marks are cut from the stream, so
    neither the browser nor the scrollback ever sees them. The agent gets the output between `C` and `D`, the exit
    status and the `cwd`. Multi-line commands go as a bracketed paste (bash/zsh only); `sudo=True` becomes `sudo sh -c '…'` and
    the stored password is typed at the `[sudo] password` prompt (once; a second prompt sends Ctrl-C).
  - Devices without bash/zsh (Junos, Cisco …): `learn_prompt` remembers the prompt (the host name part of
    `user@host>`), a command ends when it is back and the output is quiet; no exit status, no sudo. A pager
    (`---(more)---`, `--More--`) is answered with a space as soon as it appears (`Shell._pager`), so a long
    `show` arrives whole instead of holding the terminal; the marker is cut from the result.
    A device CLI takes neither `;` nor a paste, so a multi-line command is typed line by line
    (`Shell._run_lines`), each when the prompt is back; a line the device refuses (`DEVICE_ERROR`)
    stops the rest and the result's `stderr` says which lines were not sent.
  - Turn-taking (`busy_reason`): the agent waits (20 s) while the operator's own command runs, a full-screen
    program is open (alt screen) or 2+ characters were typed on the prompt line (`Shell.typed`; escape sequences such as focus
    reports and arrows do not count, and one stray character is cleared with Ctrl-E Ctrl-U before the command), then refuses with `TerminalBusy`
    (→ `ToolRefused`). The operator may type or press Ctrl-C at any time; a timeout sends Ctrl-C itself.
  - The UI hears `("agent", {state, command})` events (WS message `agent`) and shows an "Agent: …" badge on
    the terminal and brings that host's tile to the front (several hosts in one session). The agent never goes around the terminal:
    `run_command` adds the terminal's pane to the tab (`panes.add`) and `hub.agent_run` opens the shell when it
    is not running; it refuses with `TerminalError` when the shell cannot be driven (no marks and no prompt). A
    run without a session (no tab) is refused the same way. `open_in_tab(kind, path, host_id)` shows the operator
    a note, a file of a host or a terminal as a pane (no approval: it only shows; registered `sequential=True`,
    so in a response that writes a note and opens it the write is done first); `read_terminal(host_id,
    terminal=n)` reads a terminal of the tab (without `terminal`: the agent's own). `run_command(terminal=n)` types into another
    terminal of the tab on the host (it must be open and not hidden; `tooling.agent_terminal_key`), and
    `wait=False` types the command and returns at once (`Shell.run(wait=False)`, bash/zsh only): the terminal
    stays busy for the agent until its prompt is back, and it watches from a second terminal. Panes the operator hid from
    the agent are left out of all of this (`docs/workspace.md`, "Panes hidden from the agent").
- `Agent(retries=3)`: a refused tool call (`ModelRetry`, e.g. a patch whose `old` does not match) may fail three
  times before the run dies with "exceeded max retries" (the default of 1 killed a run on the second miss);
  `textedit` refusals say why (whitespace, CRLF, file changed).
- Tests drive the agent with a scripted `FunctionModel` (see `tests/test_agent.py`) — no LLM calls.
- Frontend: `src/components/session/` (tab content, `SessionChat` on AI SDK `useChat`, history and
  new-session dialogs) + `src/components/chat/`. The chat is composed from shadcn blocks following
  the shadcn AI Elements patterns (https://ui.shadcn.com/docs/ai-elements, each page has a `.md`
  version); there is no `components/ai-elements` folder any more:
  - the thread and the composer are at most `CHAT_WIDTH` (max-w-4xl) wide and centred, so a chat
    that is the only pane of a tab does not stretch across the screen;
  - thread: `MessageScroller` (auto-scroll follows the end of the conversation; a new user message scrolls to the bottom, nothing is pinned to the top), `Message` +
    `Bubble` for the user's turn, `Empty` + suggestion buttons for a new conversation;
  - an agent turn is split into blocks in reading order (`toBlocks`): markdown text
    (`chat/markdown.tsx`, Streamdown), runs of steps, and approval requests;
  - steps (`chat/tool-call.tsx`) are `Trace` rows: reasoning, `run_command` (Terminal pattern:
    the command line is the row, command and output in `CodeBlock`s inside), other tools; a run
    of 4+ steps folds into one "Worked through N steps" line (Chain of Thought pattern), open
    while the agent is still working on it;
  - a tool call waiting for approval is a plain card above the composer, where the plan is
    (`ToolConfirm`: the question, the command / diff / reason from `describeApproval`, Deny /
    Approve; `ToolQuestion` for `ask_user`), put there by `SessionChat` for every pending call
    of the last message, in a column that scrolls when there are many; in the conversation the
    call is the line "Waiting for your go-ahead" (`ToolApproval`);
  - composer (`chat/prompt-input.tsx`, Prompt Input pattern): the session's hosts above; an
    `InputGroup` that is one line (image `Attachment`s on top when there are any): attach on the
    left, the textarea (transparent, over `chat/markdown-highlight.tsx` which draws the same text with
    the markdown marks coloured: colours only, nothing that changes a glyph's width), send (and stop while the agent works) on the right (they stay at the bottom as the text grows);
    under the box a thin row with `ModelPicker` (model + effort) on the left and the context meter
    on the right.
  - context meter (`chat/context-usage.tsx`, Context pattern): `AgentSession.usage` is updated
    after every run (`context_tokens` = the last request's input + output, the other numbers add
    up over the session) and shown against the model's `context_window` from the catalog
    (Anthropic's `max_input_tokens`; for other providers the meter shows the tokens only); the session is refetched when a run finishes;
  - Retry on the last answer is `useChat`'s `regenerate` (`trigger: "regenerate-message"`): the
    agent redoes the turn, commands included. Not offered while an approval is pending.

