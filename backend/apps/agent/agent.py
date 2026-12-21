"""The ShellPair agent (Pydantic AI). The tools live in `tooling.py`, the models in `providers.py`."""

from pydantic_ai import (
    Agent,
    ApprovalRequired,
    DeferredToolRequests,
    ModelRetry,
    RunContext,
    ToolOutput,
)
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.anthropic import AnthropicModelSettings

from . import files_tools, memory, net_tools, plan, tooling, web
from .tooling import AgentDeps

# Claude Sonnet 5.5 always thinks (adaptive); effort stays at the model default (`high`). Its
# thinking `display` defaults to "omitted" (blocks arrive with empty text), so ask for summaries:
# they stream to the chat as reasoning parts. Other providers ignore the `anthropic_*` keys.
agent = Agent(
    deps_type=AgentDeps,
    # `suggest_replies` is an output tool: calling it after the text of an answer ends the run in
    # the same request. An ordinary tool would cost one more request just to hear "done".
    output_type=[
        str,
        DeferredToolRequests,
        ToolOutput(
            tooling.ReplySuggestions,
            name="suggest_replies",
            description=(
                "Offer the operator replies they can send with one click, shown under your answer. "
                "Call it last, alone, after the text of your answer: it ends your turn."
            ),
        ),
    ],
    name="shellpair",
    # One retry (the default) kills the whole run on the second refused call of a tool: a patch whose
    # text does not match twice in a row is routine. Refusals carry a hint; three tries before the
    # run is given up.
    retries=3,
    model_settings=AnthropicModelSettings(
        anthropic_thinking={"type": "adaptive", "display": "summarized"},
        # Prompt caching: without it every request of a run pays for the whole conversation again.
        # `anthropic_cache` moves a breakpoint to the end of the conversation as it grows (tools and
        # system prompt come before it, so they are cached with it); the second keeps the tool
        # definitions cached on their own. All our instructions are dynamic functions, which
        # Pydantic AI does not mark with a breakpoint of their own (`anthropic_cache_instructions`
        # would do nothing), hence `tooling.snapshot` keeps them identical inside a run.
        # The lifetime is one hour (`True` would be five minutes): an operator pauses between
        # messages to look at a server, and a miss re-reads the whole prompt at full price. A write
        # costs 2x instead of 1.25x, a read 0.1x either way; the lifetime renews on every hit.
        anthropic_cache="1h",
        anthropic_cache_tool_definitions="1h",
        # The model calls web search / fetch itself, not from a code-execution sandbox ("dynamic
        # filtering"): that mode interleaves server tools with our tools in one response, which
        # the API refuses to take back in the history (see `history.py`), and costs a sandbox.
        anthropic_web_tools_allowed_callers=["direct"],
    ),
)


@agent.output_validator
async def _replies_follow_an_answer(ctx: RunContext[AgentDeps], output):
    """`suggest_replies` ends the turn: it may not stand in for the answer (the operator would
    see only the buttons, the thinking is hidden)."""
    if isinstance(output, tooling.ReplySuggestions):
        last = ctx.messages[-1] if ctx.messages else None
        has_text = isinstance(last, ModelResponse) and any(
            isinstance(p, TextPart) and p.content.strip() for p in last.parts
        )
        if not has_text:
            raise ModelRetry(
                "The operator sees only the text of your answer, not your thinking. Write the "
                "answer, then call suggest_replies in the same response."
            )
    return output


@agent.instructions
def base_instructions() -> str:
    return tooling.base_instructions()


@agent.instructions
def notes_rule() -> str:
    return memory.rule("host-notes")


@agent.instructions
def groups_rule() -> str:
    return memory.rule("groups")


@agent.instructions
def user_notes_rule() -> str:
    return memory.rule("operator-notes")


@agent.instructions
async def selected_hosts(ctx: RunContext[AgentDeps]) -> str:
    return await tooling.snapshot(
        ctx.deps, "hosts", lambda: tooling.hosts_instructions(ctx.deps)
    )


@agent.instructions
async def open_in_the_tab(ctx: RunContext[AgentDeps]) -> str:
    return await tooling.snapshot(ctx.deps, "tab", lambda: tooling.tab_instructions(ctx.deps))


@agent.tool
async def list_hosts(ctx: RunContext[AgentDeps]) -> list[dict]:
    """
    List the hosts of this session's groups (id, name, group, location in the tree). `online` is
    whether its SSH port answered just now (null: behind a jump host, not checked), `last_seen`
    when it last did.
    `attached` says which ones you may use; ask for another with request_host. A host of
    another group is added by the operator.
    """
    return await tooling.list_hosts(ctx.deps)


@agent.tool
async def request_host(ctx: RunContext[AgentDeps], host_id: int, reason: str) -> dict:
    """
    Ask the operator to attach one more host to this session; they approve or deny. Only a host
    that list_hosts shows, and only when the task needs it.

    Args:
        host_id: Id of the host, from list_hosts.
        reason: Why the task needs it, in one sentence (shown to the operator).
    """
    try:
        return await tooling.request_host(
            ctx.deps, host_id, reason, approved=ctx.tool_call_approved
        )
    except tooling.ToolRefused as e:
        raise ModelRetry(str(e)) from e
    except tooling.NeedsApproval:
        raise ApprovalRequired() from None


@agent.tool
async def ask_user(ctx: RunContext[AgentDeps], questions: list[tooling.Question]) -> dict:
    """
    Ask the operator questions and wait for their answers. Only for a decision that is theirs:
    one you cannot settle from the request, the hosts, or a sensible default.

    - They can always write their own answer instead of picking an option, or skip a question
      (it comes back empty).
    - If you recommend an option, make it the first one and add "(Recommended)" to its label.
    - Each question must stand on its own: if it depends on something you found, say so in it.
    - One question with two options and no descriptions is shown as two buttons, the first the
      main one: the form for a yes or no ("Install Docker on web1?": "Yes, install" / "No, not
      now").

    Args:
        questions: 1-4 questions: everything you need to know now, in one call.
    """
    answer = (ctx.tool_call_metadata or {}).get("answer", "") if ctx.tool_call_approved else None
    try:
        return await tooling.ask_user(ctx.deps, questions, answer)
    except tooling.ToolRefused as e:
        raise ModelRetry(str(e)) from e
    except tooling.NeedsApproval:
        raise ApprovalRequired() from None


@agent.tool
async def run_command(
    ctx: RunContext[AgentDeps],
    host_id: int,
    command: str,
    timeout_seconds: int = 300,
    sudo: bool = False,
    terminal: int = 0,
    wait: bool = True,
) -> dict:
    """
    Run a non-interactive command on a host and return its exit status, stdout and stderr.
    It is typed into your terminal on that host in the operator's tab (opened if it is not), so
    they see it run.

    Args:
        host_id: Id of the target host; must be one attached to this session (see list_hosts).
        command: Shell command. On a network device (no bash) put one CLI command per line: the lines are typed
            one by one, and a line the device refuses stops the rest.
        timeout_seconds: Kill the command after this many seconds (max 3600).
        sudo: Run with root privileges. Use this instead of prefixing the command with `sudo`.
            Network devices have no sudo.
        terminal: Another terminal of the tab on that host, by its number (open_in_tab with
            kind "terminal" opens one and answers with the number). 0 = your own terminal.
        wait: False types the command and returns at once, without its output: for something
            long that you want to watch from another terminal. That terminal is busy until the
            command ends; read it with read_terminal. Not on network devices.
    """
    try:
        return await tooling.run_command(
            ctx.deps, host_id, command, timeout_seconds, sudo, terminal=terminal, wait=wait
        )
    except tooling.ToolRefused as e:
        raise ModelRetry(str(e)) from e


# Sequential: the model writes a note and opens it in one response, and tool calls of one
# response run at once; this one waits for the calls before it.
@agent.tool(sequential=True)
async def open_in_tab(
    ctx: RunContext[AgentDeps], kind: str, path: str = "", host_id: int | None = None
) -> dict:
    """
    Show something to the operator as a pane of their tab, next to this chat: a note you wrote
    (a plan, a report), a file on a host, or a terminal. It only shows: nothing is changed, and
    it works when nobody is looking (the pane is there when they come back).

    Args:
        kind: "note" (a file of the notes), "file" (a file on a host) or "terminal".
        path: The note's path, or the absolute path of the file on the host.
        host_id: For "file" and "terminal": a host attached to this session.
    """
    try:
        return await tooling.open_in_tab(ctx.deps, kind, path, host_id)
    except tooling.ToolRefused as e:
        raise ModelRetry(str(e)) from e


@agent.tool
async def read_terminal(
    ctx: RunContext[AgentDeps], host_id: int, max_lines: int = 100, terminal: int = 0
) -> str:
    """
    Read the recent output of a terminal of the operator's tab on a host, e.g. to see an error
    they are looking at. Without `terminal` it is the one your commands are typed into; a number
    is another terminal on the same host, as "Open in the operator's tab" lists them.
    """
    try:
        return await tooling.read_terminal(ctx.deps, host_id, max_lines, terminal)
    except tooling.ToolRefused as e:
        raise ModelRetry(str(e)) from e


@agent.tool
async def wait(ctx: RunContext[AgentDeps], seconds: float, reason: str = "") -> dict:
    """
    Pause for a number of seconds (1 to 300), then continue. Use it to let something finish
    (a restart, a boot, a job) before you check it; it does not touch any host.

    Args:
        seconds: How long to wait.
        reason: What you are waiting for, in a few words (shown to the operator).
    """
    return await tooling.wait(ctx.deps, seconds, reason)


@agent.tool
async def update_host_notes(
    ctx: RunContext[AgentDeps], host_id: int, text: str, mode: str = "append"
) -> dict:
    """
    Write to a host's notes (the "Host notes" rule says what belongs there).

    Args:
        host_id: Id of the host; must be one attached to this session.
        text: The entry to add, or with mode "replace" the complete new notes.
        mode: "append" (default) adds an entry and puts today's date before it (do not write
            the date yourself); "replace" rewrites all notes.
    """
    try:
        return await tooling.update_host_notes(ctx.deps, host_id, text, mode)
    except tooling.ToolRefused as e:
        raise ModelRetry(str(e)) from e


@agent.tool
async def update_group_description(ctx: RunContext[AgentDeps], group_id: int, text: str) -> dict:
    """
    Rewrite the description of a group of your hosts (the "Groups" rule says what belongs there).

    Args:
        group_id: Id of the group, as "Their groups" lists it.
        text: The complete new description; "" clears it.
    """
    try:
        return await tooling.update_group_description(ctx.deps, group_id, text)
    except tooling.ToolRefused as e:
        raise ModelRetry(str(e)) from e


@agent.tool
async def memory_patch(ctx: RunContext[AgentDeps], edits: list[dict]) -> dict:
    """
    Change your memory (AGENTS.md): exact find-and-replace edits applied together. Each edit's
    `old` must match exactly one place of the current text (include enough surrounding lines to
    make it unique) and edits must not overlap; if any edit fails nothing is changed. If the
    memory is empty, send one edit with `old` "" and the whole text as `new`.

    Args:
        edits: List of {"old": "text to find", "new": "replacement"}.
    """
    try:
        return await tooling.memory_patch(ctx.deps, edits)
    except tooling.ToolRefused as e:
        raise ModelRetry(str(e)) from e


files_tools.register(agent)
web.register(agent)
net_tools.register(agent)
plan.register(agent)  # last: its instructions (the current plan) come last in the prompt
