"""
The agent types into the operator's own terminal (`apps/terminals/shell.py`). Marks and
turn-taking are checked on the real bash of the dev SSH target and on the parser alone.
"""

import asyncio
import re

import pytest

from apps.terminals.hub import hub
from apps.terminals.shell import Shell, TerminalBusy, TerminalError, clean_output

from .conftest import make_ssh_host, make_user, requires_ssh

pytestmark = [pytest.mark.django_db(transaction=True)]


@pytest.fixture(autouse=True)
async def _cleanup_hub():
    yield
    await hub.close_all()


# --- the parser on its own ------------------------------------------------------------------


def test_clean_output_drops_escapes_and_redrawn_lines():
    raw = b"\x1b[32mok\x1b[0m\r\nprogress 10%\rprogress 100%\r\ndone\r\n"
    assert clean_output(raw) == "ok\nprogress 100%\ndone"


async def test_marks_are_cut_out_even_when_split_between_chunks():
    shown = []
    shell = Shell(emit=shown.append, send=lambda data: None)
    shell.mode = "marks"
    for chunk in (b"out\x1b]13", b"3;D;0;/tmp\x07\x1b]133;A\x07$ ", b"x\x1b[31m"):
        shell.feed(chunk)
    assert b"".join(shown) == b"out$ x\x1b[31m"  # nothing of the marks, other escapes intact
    assert shell.at_prompt and shell.cwd == "/tmp"


async def test_operator_typing_on_the_prompt_makes_the_terminal_busy():
    shell = Shell(emit=lambda data: None, send=lambda data: None)
    shell.mode = "marks"
    shell.feed(b"\x1b]133;A\x07$ ")
    assert shell.busy_reason() is None
    shell.operator_input(b"ls -")
    with pytest.raises(TerminalBusy, match="typed something"):
        await shell.run("true", wait_idle=0.2)
    shell.feed(b"\r\n\x1b]133;D;0;/\x07\x1b]133;A\x07$ ")  # Enter: a fresh prompt
    assert shell.busy_reason() is None


async def test_a_stray_key_or_two_is_cleared_instead_of_blocking_the_agent():
    sent = []
    shell = Shell(emit=lambda data: None, send=sent.append)
    shell.mode = "marks"
    shell.feed(b"\x1b]133;A\x07$ ")
    shell.operator_input(b"\x1b[I")  # focus report, an arrow key: not typing
    shell.operator_input(b"\x1b[D")
    assert shell.typed == 0
    shell.operator_input(b"l")
    assert shell.busy_reason() is None
    shell.operator_input(b"s\x7f")  # a character and its backspace
    assert shell.busy_reason() is None
    task = asyncio.ensure_future(shell.run("true", wait_idle=0.2))
    await asyncio.sleep(0.05)
    assert sent[:2] == [b"\x05\x15", b"true\r"]
    shell.feed(b"\x1b]133;C\x07")
    shell.feed(b"\x1b]133;D;0;/\x07\x1b]133;A\x07$ ")
    await task


# --- real bash ------------------------------------------------------------------------------


async def terminal(mode: str = "marks"):
    user = await make_user()
    host = await make_ssh_host()
    session = await hub.terminal("tab-1", str(host.id))
    await asyncio.wait_for(session.shell.ready.wait(), 20)
    assert session.shell.mode == mode, bytes(session.scrollback)
    return user, host, session


@requires_ssh
async def test_the_shell_state_persists_between_agent_commands():
    _user, host, session = await terminal()

    def run(cmd, **kw):
        return hub.agent_run("tab-1", host.id, cmd, **kw)

    first = await run("cd /tmp && export SHELLPAIR_X=kept && echo hi")
    assert (first.stdout, first.exit_status, first.cwd) == ("hi", 0, "/tmp")
    second = await run('pwd; echo "$SHELLPAIR_X"')
    assert second.stdout == "/tmp\nkept" and second.cwd == "/tmp"  # one shell, state kept

    failed = await run("false")
    assert failed.exit_status == 1 and failed.stdout == ""
    err = await run("echo to-stderr >&2; (exit 3)")  # a bare `exit` would end the shell itself
    assert "to-stderr" in err.stdout and err.exit_status == 3

    # What the operator sees: the commands and their output, and none of our marks.
    seen = bytes(session.scrollback)
    assert b"cd /tmp && export SHELLPAIR_X=kept" in seen and b"kept" in seen
    assert b"133;" not in seen and b"__shellpair_pc" not in seen


@requires_ssh
async def test_a_multiline_command_and_the_same_terminal_for_the_tab():
    _user, host, session = await terminal()
    again = await hub.terminal("tab-1", str(host.id))
    assert again is session  # the tab attaches to the agent's shell and not to a second one
    other = await hub.terminal("tab-2", str(host.id))
    assert other is not session

    result = await hub.agent_run("tab-1", host.id, "for i in 1 2 3; do\n  echo line-$i\ndone")
    assert result.stdout == "line-1\nline-2\nline-3" and result.exit_status == 0


@requires_ssh
async def test_a_timeout_interrupts_and_the_terminal_stays_usable():
    _user, host, _ = await terminal()
    slow = await hub.agent_run("tab-1", host.id, "sleep 30", timeout=1)
    assert slow.timed_out and slow.exit_status is None
    after = await hub.agent_run("tab-1", host.id, "echo alive")
    assert after.stdout == "alive"


@requires_ssh
async def test_a_command_of_the_operator_blocks_the_agent_until_it_ends():
    _user, host, session = await terminal()
    session.write(b"sleep 1.5; echo operator-done\r")  # the operator's own command
    await asyncio.sleep(0.3)
    with pytest.raises(TerminalBusy, match="started by the operator"):
        await session.shell.run("echo nope", wait_idle=0.2)
    # Given time, the agent waits its turn instead of failing.
    result = await hub.agent_run("tab-1", host.id, "echo agent-turn")
    assert result.stdout == "agent-turn"
    assert b"operator-done" in bytes(session.scrollback)


# --- devices: no bash, the prompt ends a command --------------------------------------------


@requires_ssh
async def test_a_device_style_terminal_ends_commands_at_the_prompt(monkeypatch):
    monkeypatch.setattr("apps.terminals.hub.PROBE", "true")  # "no bash or zsh here": no marks
    _user, host, _ = await terminal("prompt")

    hi = await hub.agent_run("tab-1", host.id, "echo hi")
    assert (hi.stdout, hi.exit_status) == ("hi", None)  # no exit status
    await hub.agent_run("tab-1", host.id, "cd /tmp")
    kept = await hub.agent_run("tab-1", host.id, "pwd")
    assert kept.stdout == "/tmp"  # the same shell

    slow = await hub.agent_run("tab-1", host.id, "sleep 30", timeout=1)
    assert slow.timed_out
    again = await hub.agent_run("tab-1", host.id, "echo back")
    assert again.stdout == "back"

    with pytest.raises(TerminalError, match="no sudo"):
        await hub.agent_run("tab-1", host.id, "id", sudo=True)


@requires_ssh
async def test_the_ui_hears_when_the_agent_runs_a_command():
    _user, host, session = await terminal()
    _, queue = session.attach()
    await hub.agent_run("tab-1", host.id, "echo x")
    events = []
    while not queue.empty():
        kind, payload = queue.get_nowait()
        if kind == "agent":
            events.append((payload["state"], payload["command"]))
    assert events == [("running", "echo x"), ("idle", "")]


async def test_a_device_pager_is_paged_through_by_itself():
    """Junos `---(more)---` held the terminal until the timeout; now the agent presses space."""
    keys, shown = [], []
    shell = Shell(emit=shown.append, send=keys.append)
    shell.mode = "prompt"
    shell._prompt = re.compile(rb"(?:^|\n)[^\n]*WAW12[^\n]*[>#$%] ?$")
    shell.feed(b"\r\nadmin@WAW12-CRS24> ")
    shell.last_output -= 5  # quiet: the prompt has been there for a while

    task = asyncio.create_task(shell.run("show interfaces terse", wait_idle=1))
    await asyncio.sleep(0.1)
    assert keys == [b"show interfaces terse\r"]
    shell.feed(b"show interfaces terse\r\nInterface  Admin\r\net-0/0/0  up\r\n---(more)---")
    await asyncio.sleep(0.05)
    assert keys[1:] == [b" "]  # the pager is answered at once, only once per page
    # The device wipes the marker with spaces and carriage returns and goes on on the same line.
    shell.feed(b"\r             \ret-0/0/1  up\r\n---(more 50%)---")
    shell.feed(b"\r             \rae0       up\r\nadmin@WAW12-CRS24> ")
    result = await task
    assert keys[1:] == [b" ", b" "]
    assert result.stdout == "Interface  Admin\net-0/0/0  up\net-0/0/1  up\nae0       up"
    assert "more" not in result.stdout and "admin@" not in result.stdout


def device_shell():
    keys, shown = [], []
    shell = Shell(emit=shown.append, send=keys.append)
    shell.mode = "prompt"
    shell._prompt = re.compile(rb"(?:^|\n)[^\n]*WAW11[^\n]*[>#$%] ?$")
    shell.feed(b"\r\n[edit]\r\nadmin@WAW11-CRS23# ")
    shell.last_output -= 5  # quiet: the prompt has been there for a while
    return shell, keys


async def test_a_device_gets_a_multiline_command_line_by_line():
    """A Junos CLI takes neither `;` nor a paste (`00~show`): each line waits for the prompt."""
    shell, keys = device_shell()
    command = "set system location building a\n\nset system location floor 1\nshow | compare"
    task = asyncio.create_task(shell.run(command, wait_idle=1))
    await asyncio.sleep(0.1)
    assert keys == [b"set system location building a\r"]  # no paste brackets, one line only
    shell.feed(b"set system location building a\r\n\r\n[edit]\r\nadmin@WAW11-CRS23# ")
    await asyncio.sleep(0.5)
    assert keys[1:] == [b"set system location floor 1\r"]
    shell.feed(b"set system location floor 1\r\n\r\n[edit]\r\nadmin@WAW11-CRS23# ")
    await asyncio.sleep(0.5)
    assert keys[2:] == [b"show | compare\r"]
    shell.feed(b"show | compare\r\n[edit system]\r\n+  location {\r\n+  }\r\n\r\n[edit]\r\n")
    shell.feed(b"admin@WAW11-CRS23# ")
    result = await task
    assert not result.error and not result.timed_out
    assert "+  location {" in result.stdout and "set system location floor 1" in result.stdout
    assert not result.stdout.endswith("# ")


async def test_a_line_the_device_refuses_stops_the_rest():
    shell, keys = device_shell()
    task = asyncio.create_task(shell.run("set sistem location floor 1\ncommit", wait_idle=1))
    await asyncio.sleep(0.1)
    shell.feed(b"set sistem location floor 1\r\n      ^\r\nsyntax error.\r\n[edit]\r\n")
    shell.feed(b"admin@WAW11-CRS23# ")
    result = await task
    assert keys == [b"set sistem location floor 1\r"]  # `commit` never reached the device
    assert "Line 1 of 2 was refused" in result.error and "syntax error" in result.stdout


async def test_a_message_printed_by_the_device_does_not_keep_the_terminal_busy():
    """After `commit confirmed` ran out Junos prints a broadcast and draws no new prompt."""
    shell, _ = device_shell()
    shell.feed(b"\r\nBroadcast Message from root@WAW11-CRS23\r\n")
    shell.feed(b"Commit was not confirmed; automatic rollback complete.\r\n\r\n")
    assert shell.busy_reason() is not None  # it is still printing
    shell.last_output -= 5
    assert shell.busy_reason() is None
    # A command of the operator is different: Enter was pressed and the prompt is not back.
    shell.operator_input(b"request system snapshot")
    shell.operator_input(b"\r")
    shell.feed(b"request system snapshot\r\n")
    shell.last_output -= 60
    assert "operator" in shell.busy_reason()
    shell.feed(b"done\r\n\r\n[edit]\r\nadmin@WAW11-CRS23# ")
    shell.last_output -= 5
    assert shell.busy_reason() is None


@requires_ssh
async def test_the_agent_reads_any_terminal_of_its_tab_and_no_other():
    from apps.agent import tooling
    from apps.agent.models import AgentSession

    host = await make_ssh_host()
    deps = tooling.AgentDeps(session_id="tab-1", host_ids=[host.id])
    await AgentSession.objects.acreate(id="tab-1")
    assert "not open" in await tooling.read_terminal(deps, host.id)
    await AgentSession.objects.filter(pk="tab-1").aupdate(panes=[str(host.id), f"{host.id}:2"])

    first = await hub.terminal("tab-1", str(host.id))
    first.emit(b"first-output\r\n")
    second = await hub.terminal("tab-1", f"{host.id}:2")
    second.emit(b"second-output\r\n")
    other_tab = await hub.terminal("tab-2", str(host.id))
    other_tab.emit(b"another-tab\r\n")

    seen = await tooling.read_terminal(deps, host.id)
    assert "first-output" in seen and "second-output" not in seen and "another-tab" not in seen
    assert "second-output" in await tooling.read_terminal(deps, host.id, terminal=2)
    assert "not open" in await tooling.read_terminal(deps, host.id, terminal=3)

    # A run without a session gets no terminal at all.
    with pytest.raises(TerminalError, match="no session tab"):
        await hub.agent_run(None, host.id, "echo x")


@requires_ssh
async def test_the_agent_opens_its_terminal_itself_with_nobody_watching():
    from apps.agent import tooling
    from apps.agent.models import AgentSession

    from .test_agent import make_session

    user = await make_user()
    host = await make_ssh_host()
    await make_session(user, host, session_id="tab-1")
    deps = tooling.AgentDeps(session_id="tab-1", host_ids=[host.id])

    assert hub.find("tab-1", str(host.id)) is None
    result = await tooling.run_command(deps, host.id, "echo hi")
    assert result["stdout"] == "hi"
    # The terminal it typed into is a pane of the tab now: the operator finds it there.
    assert hub.find("tab-1", str(host.id)) is not None
    assert (await AgentSession.objects.aget(pk="tab-1")).panes == [str(host.id)]

    # Closing the pane ends the shell; the next command opens a new one.
    from apps.agent import panes

    await panes.remove("tab-1", str(host.id))
    assert hub.find("tab-1", str(host.id)) is None
    assert (await tooling.run_command(deps, host.id, "echo again"))["stdout"] == "again"


@requires_ssh
async def test_a_command_started_without_waiting_runs_on_while_the_agent_uses_another_terminal():
    from apps.agent import tooling
    from apps.agent.models import AgentSession

    from .test_agent import make_session

    user = await make_user()
    host = await make_ssh_host()
    await make_session(user, host, session_id="tab-1")
    deps = tooling.AgentDeps(session_id="tab-1", host_ids=[host.id])

    started = await tooling.run_command(
        deps, host.id, "sleep 2; echo long-job-$((40+2))", wait=False
    )
    assert started["started"] is True and started["terminal"] == 1
    # Its terminal is busy with it; a second one is opened and used meanwhile.
    opened = await tooling.open_in_tab(deps, "terminal", host_id=host.id)
    assert opened == {"opened": f"{host.id}:2", "terminal": 2}
    other = await tooling.run_command(deps, host.id, "echo from-the-second", terminal=2)
    assert other["stdout"] == "from-the-second" and other["terminal"] == 2
    assert "long-job-42" not in await tooling.read_terminal(deps, host.id, terminal=1)

    async def finished() -> bool:
        return "long-job-42" in await tooling.read_terminal(deps, host.id, terminal=1)

    async with asyncio.timeout(10):
        while not await finished():
            await asyncio.sleep(0.2)
    # The first terminal is free again.
    assert (await tooling.run_command(deps, host.id, "echo free"))["stdout"] == "free"
    assert (await AgentSession.objects.aget(pk="tab-1")).panes == [str(host.id), f"{host.id}:2"]

    # A terminal that is not open, or that the operator hid, is not the agent's to type into.
    from apps.agent import panes

    with pytest.raises(tooling.ToolRefused, match="not open"):
        await tooling.run_command(deps, host.id, "echo x", terminal=5)
    await panes.hide("tab-1", f"{host.id}:2", True)
    with pytest.raises(tooling.ToolRefused, match="not open"):
        await tooling.run_command(deps, host.id, "echo x", terminal=2)
