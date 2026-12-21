"""
The shared terminal: the agent types into the operator's own PTY, like a second user at the same
keyboard. Everything it runs is visible, and `cd`, exports, an open `configure` mode and the shell
history belong to one shell that both of them use.

To know where a command ends (and how it ended) the shell is taught to print invisible OSC 133
marks (the same protocol VS Code and Warp use for their shell integration):

    ESC ] 133 ; A BEL                 a prompt is about to be drawn: the shell is idle
    ESC ] 133 ; C BEL                 a command line was accepted and starts running
    ESC ] 133 ; D ; <status> ; <cwd> BEL   it finished

`Shell` is the state machine behind one `TerminalSession`. It is plain asyncio and bytes (it gets
`emit` and `send` callbacks), so it is tested without SSH. The marks never reach the browser or
the scrollback; they are cut out of the stream here.
"""

import asyncio
import contextlib
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

MARK = re.compile(rb"\x1b\]133;([ACD])(?:;([^\x07\x1b]*))?\x07")
_MARK_HEAD = b"\x1b]133;"
_SUDO = rb"\[sudo\] password for [^\n:]*: ?"
SUDO_PROMPT = re.compile(_SUDO + rb"$")  # the shell waits for the password
SUDO_ASKED = re.compile(_SUDO)  # ... and the same text once it was answered
ALT_SCREEN = re.compile(rb"\x1b\[\?(?:1049|1047|47)([hl])")
_ANSI = re.compile(
    rb"\x1b\[[0-9;?<=>]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Za-z0-9]|\x1b[=>78]"
)

# A device's pager waiting for a key: Junos `---(more)---` / `---(more 40%)---`, Cisco/Dell `--More--`.
_PAGER = rb"(?:-{3}\(more(?: \d+%)?\)-{3}|-{2} ?more ?-{2}|<-+ ?more ?-+>)"
PAGER_WAITING = re.compile(_PAGER + rb"\s*$", re.IGNORECASE)
PAGER_TEXT = re.compile(_PAGER.decode(), re.IGNORECASE)
# How a device CLI says no: the caret under the offending word (Junos, OS10, IOS) or an error line.
DEVICE_ERROR = re.compile(
    r"^\s*\^\s*$|^(?:syntax error|unknown command|error:|% ?(?:error|invalid|incomplete|unknown"
    r"|ambiguous|unrecognized))",
    re.IGNORECASE | re.MULTILINE,
)

OUTPUT_LIMIT = 32 * 1024  # what the agent gets back: the tail
COLLECT_LIMIT = 256 * 1024  # what is kept while a command runs
TYPED_LIMIT = 2  # fewer characters than this on the prompt line are a stray key: the agent clears them

# One line typed (invisibly: its echo is swallowed) into a fresh bash or zsh. It is idempotent.
# `$?` is read before anything else runs, so the status is the command's own.
_MARK_FN = (
    "__shellpair_pc() { local s=$?; "
    "printf '\\033]133;D;%s;%s\\007\\033]133;A\\007' \"$s\" \"$PWD\"; return $s; }"
)
SNIPPETS = {
    "bash": (
        f"{_MARK_FN}; PS0=$'\\033]133;C\\007'; "
        'case ";${PROMPT_COMMAND};" in *";__shellpair_pc;"*) ;; '
        '*) PROMPT_COMMAND="__shellpair_pc${PROMPT_COMMAND:+;$PROMPT_COMMAND}";; esac'
    ),
    "zsh": (
        f"{_MARK_FN}; __shellpair_pe() {{ printf '\\033]133;C\\007'; }}; "
        "precmd_functions=(__shellpair_pc ${precmd_functions:#__shellpair_pc}); "
        "preexec_functions=(__shellpair_pe ${preexec_functions:#__shellpair_pe})"
    ),
}
# Run on an exec channel of its own to learn what the login shell is: prints "bash", "zsh" or nothing.
PROBE = 'printf %s "${BASH_VERSION:+bash}${ZSH_VERSION:+zsh}"'


class TerminalError(Exception):
    """The agent cannot use the terminal for this; the message is for the model."""


class TerminalBusy(TerminalError):
    """The terminal cannot take a command now: the operator is in the middle of something."""


@dataclass
class RunResult:
    stdout: str
    exit_status: int | None
    timed_out: bool
    truncated: bool
    cwd: str = ""
    error: str = ""


@dataclass(eq=False)
class Run:
    command: str
    sudo_password: str | None = None
    out: bytearray = field(default_factory=bytearray)
    truncated: bool = False
    sudo_sent: int = 0
    pager_len: int = -1  # the output length at which the pager was last answered
    error: str = ""
    done: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())


def clean_output(raw: bytes) -> str:
    """Terminal bytes to the text a person would have read: no escapes, no redrawn `\\r` lines."""
    text = _ANSI.sub(b"", raw).decode(errors="replace").replace("\r\n", "\n")
    while (erased := re.sub(r"[^\n\x08]\x08", "", text)) != text:  # a char and its backspace
        text = erased
    text = text.replace("\x08", "")
    lines = [line.rsplit("\r", 1)[-1] for line in text.split("\n")]
    return "\n".join(lines).strip("\n")


class Shell:
    """Marks, prompt state and the agent's commands for one PTY (see the module docstring)."""

    def __init__(self, emit: Callable[[bytes], None], send: Callable[[bytes], None]) -> None:
        self._emit = emit
        self._send = send
        # pending → marks (bash/zsh, exact) | prompt (devices: the learned prompt ends a command,
        # there is no exit status) | none (the agent cannot drive it)
        self.mode = "pending"
        self._prompt: re.Pattern[bytes] | None = None
        self._tail = bytearray()  # recent output, for recognising the prompt
        self.ready = asyncio.Event()  # the mode is final
        self.at_prompt = False
        self.typed = 0  # characters the operator typed on the prompt line
        # Device mode: the operator pressed Enter and the prompt has not come back since.
        self.operator_running = False
        self.alt_screen = False  # vim, less, top …
        self.cwd = ""
        self.last_output = time.monotonic()
        self.run_state: Run | None = None
        self.run_lock = asyncio.Lock()
        self.listeners: list[Callable[[str, str], None]] = []  # (state, command) for the UI
        self._injecting = False
        self._integrated = asyncio.Event()
        self._held = bytearray()
        self._carry = b""

    # --- the output side --------------------------------------------------------------------

    def feed(self, chunk: bytes) -> None:
        """Everything the PTY printed: cut out the marks, track the state, pass the rest on."""
        self.last_output = time.monotonic()
        if self.mode != "marks" and not self._injecting:
            self._tail += chunk
            del self._tail[: max(0, len(self._tail) - 2048)]
            if self.operator_running and self._prompt_shown(bytes(self._tail)):
                self.operator_running = False
            if (run := self.run_state) is not None and self.mode == "prompt":
                run.out += chunk
                self._pager(run)
            self._emit(chunk)
            return
        data, self._carry = self._carry + chunk, b""
        cut = data.rfind(b"\x1b")
        if cut >= 0 and b"\x07" not in data[cut:] and len(data) - cut < 64:
            tail = data[cut:]
            if _MARK_HEAD.startswith(tail[: len(_MARK_HEAD)]):
                data, self._carry = data[:cut], tail
        pos = 0
        for m in MARK.finditer(data):
            self._text(data[pos : m.start()])
            self._mark(m.group(1), m.group(2) or b"")
            pos = m.end()
        self._text(data[pos:])

    def _text(self, text: bytes) -> None:
        if not text:
            return
        if self._injecting:
            self._held += text  # the echo of our own setup line
            return
        for m in ALT_SCREEN.finditer(text):
            self.alt_screen = m.group(1) == b"h"
        run = self.run_state
        if run is not None:
            run.out += text
            if len(run.out) > COLLECT_LIMIT:
                del run.out[: len(run.out) - COLLECT_LIMIT]
                run.truncated = True
            self._sudo(run)
        self._emit(text)

    def _mark(self, kind: bytes, args: bytes) -> None:
        if kind == b"A":
            self.at_prompt, self.typed, self.alt_screen = True, 0, False
            if self._injecting:
                # The setup line ran and the shell drew a fresh prompt: show it over the old one,
                # so the operator sees one prompt and nothing was typed.
                self._injecting = False
                self._held.clear()
                self.mode = "marks"
                self._emit(b"\r\x1b[2K")
                self._integrated.set()
        elif kind == b"C":
            self.at_prompt = False
            if self.run_state is not None:
                self.run_state.out.clear()  # what came before is the echo of the command line
                self._notify("running", self.run_state.command)
        elif kind == b"D":
            status, _, cwd = args.partition(b";")
            if cwd:
                self.cwd = cwd.decode(errors="replace")
            run, self.run_state = self.run_state, None
            if run is not None and not run.done.done():
                try:
                    code = int(status)
                except ValueError:
                    code = None
                run.done.set_result(code)
                self._notify("idle", "")

    def _pager(self, run: Run) -> None:
        """A device's pager waits for a key: space shows the next page, so the whole output arrives."""
        tail = _ANSI.sub(b"", bytes(run.out[-120:]))
        if PAGER_WAITING.search(tail) and len(run.out) != run.pager_len:
            run.pager_len = len(run.out)
            self._send(b" ")

    def _sudo(self, run: Run) -> None:
        if run.sudo_password is None or not SUDO_PROMPT.search(bytes(run.out[-200:])):
            return
        run.sudo_sent += 1
        if run.sudo_sent == 1:
            self._send(run.sudo_password.encode() + b"\r")
        else:  # asked again: the stored password is wrong, do not keep guessing
            run.error = "sudo rejected the stored password"
            self._send(b"\x03")

    def _notify(self, state: str, command: str) -> None:
        for listener in self.listeners:
            listener(state, command)

    # --- the operator's side ----------------------------------------------------------------

    def operator_input(self, data: bytes) -> None:
        """Keys the operator typed. At the prompt they change the line the agent would type on."""
        if self.run_state is None and (self.at_prompt or self.mode == "prompt"):
            for ch in _ANSI.sub(b"", data).decode(errors="ignore"):  # keys, not the terminal's own replies
                if ch in "\r\n\x03\x15":
                    self.typed = 0
                elif ch in "\x7f\x08":
                    self.typed = max(0, self.typed - 1)
                elif ch >= " ":
                    self.typed += 1
            if self.mode == "prompt" and (b"\r" in data or b"\n" in data):
                self.operator_running = True

    # --- setting the shell up ---------------------------------------------------------------

    async def install(self, kind: str, *, quiet: float = 0.35, timeout: float = 4) -> bool:
        """Teach a running bash/zsh to print the marks. False: it did not work, mode is `none`."""
        deadline = time.monotonic() + timeout
        while time.monotonic() - self.last_output < quiet and time.monotonic() < deadline:
            await asyncio.sleep(0.05)  # startup files and the message of the day are still printing
        self._injecting = True
        self._held.clear()
        self._send(b" " + SNIPPETS[kind].encode() + b"\r")
        try:
            await asyncio.wait_for(self._integrated.wait(), timeout)
        except TimeoutError:
            self._injecting = False
            self._emit(bytes(self._held))  # whatever it was, the operator should see it
            self._held.clear()
            self.mode = "none"
            return False
        return True

    async def learn_prompt(self, *, quiet: float = 0.6, timeout: float = 6) -> bool:
        """
        A device without bash/zsh: remember what its prompt looks like (`user@host>`, `sw1#`), so
        the end of a command is the prompt coming back. Keeps `mode` at `none` when it is unclear.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() - self.last_output < quiet and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        lines = clean_output(bytes(self._tail)).splitlines()
        line = lines[-1].strip() if lines else ""
        if not (2 <= len(line) <= 80 and line[-1] in ">#$%"):
            return False
        core = line[:-1].split("@", 1)[-1]  # the host name survives a change of mode or hierarchy
        word = re.match(r"[\w.-]+", core)
        if word is None:
            return False
        self._prompt = re.compile(
            rb"(?:^|\n)[^\n]*" + re.escape(word.group(0).encode()) + rb"[^\n]*[>#$%] ?$"
        )
        self.mode = "prompt"
        return True

    def _prompt_shown(self, raw: bytes) -> bool:
        return self._prompt is not None and bool(
            self._prompt.search(clean_output(raw[-512:]).encode())
        )

    async def _run_lines(self, run: Run, timeout: float) -> RunResult:
        """
        Device mode. A CLI like Junos or OS10 takes one command per line: no `;`, and a paste
        arrives as garbage. So the lines are typed one by one, each when the prompt is back and
        the output went quiet (that is how a line ends here). A line the device refuses stops the
        rest: on a device that applies every line at once nothing may follow a mistake.
        """
        lines = [line for line in run.command.split("\n") if line.strip()]
        deadline = time.monotonic() + timeout
        timed_out, error = False, ""

        async def prompt_back(start: int, until: float) -> bool:
            while time.monotonic() < until:
                await asyncio.sleep(0.05)
                quiet = time.monotonic() - self.last_output > 0.3
                if quiet and self._prompt_shown(bytes(run.out[start:])):
                    return True
            return False

        try:
            for sent, line in enumerate(lines, 1):
                start = len(run.out)
                self._send(line.encode() + b"\r")
                if not await prompt_back(start, deadline):
                    timed_out = True
                    self._send(b"\x03")
                    await prompt_back(start, time.monotonic() + 3)
                refused = DEVICE_ERROR.search(clean_output(bytes(run.out[start:])))
                if sent < len(lines) and (timed_out or refused):
                    why = "timed out" if timed_out else "was refused by the device"
                    error = (
                        f"Line {sent} of {len(lines)} {why}: the {len(lines) - sent} line(s) "
                        "after it were not sent."
                    )
                if timed_out or refused:
                    break
        except asyncio.CancelledError:  # the run was stopped: interrupt the line in progress
            self._send(b"\x03")
            raise
        finally:
            self.run_state = None
            self._notify("idle", "")
        out = [
            PAGER_TEXT.sub("", line).rstrip() for line in clean_output(bytes(run.out)).split("\n")
        ]
        first = lines[0].strip()[:30] if lines else ""
        if len(lines) == 1 and out and first and first in out[0]:
            out = out[1:]  # the echo of the command; several lines keep theirs, to tell them apart
        if out and self._prompt_shown(out[-1].encode()):
            out = out[:-1]  # the prompt that came back
        text = "\n".join(out).strip("\n")
        return RunResult(
            stdout=text[-OUTPUT_LIMIT:],
            exit_status=None,  # a device does not report one: the output is the evidence
            timed_out=timed_out,
            truncated=run.truncated or len(text) > OUTPUT_LIMIT,
            error=error,
        )

    def close(self) -> None:
        """The PTY ended: nobody will answer a command that is still waiting."""
        self.finish_setup()
        run, self.run_state = self.run_state, None
        if run is not None and not run.done.done():
            run.done.set_result(None)

    def finish_setup(self) -> None:
        if self.mode == "pending":
            self.mode = "none"
        self.ready.set()

    # --- the agent's side -------------------------------------------------------------------

    def busy_reason(self) -> str | None:
        if self.run_state is not None:
            return "another command of the agent is still running in the terminal"
        if self.mode == "prompt":
            silence = time.monotonic() - self.last_output
            at_prompt = silence > 0.2 and self._prompt_shown(bytes(self._tail))
            # A device also prints by itself, after the prompt and without drawing a new one
            # ("Broadcast Message ... automatic rollback complete", a log line). Nobody pressed
            # Enter, so no command is running: once it is quiet the line is free.
            if not at_prompt and (self.operator_running or silence <= 1):
                return "a command is running in the terminal (started by the operator)"
            if self.typed >= TYPED_LIMIT:
                return "the operator has typed something on the prompt line"
            return None
        if self.alt_screen:
            return "a full-screen program (vim, less, top …) is open in the terminal"
        if not self.at_prompt:
            return "a command is running in the terminal (started by the operator)"
        if self.typed >= TYPED_LIMIT:
            return "the operator has typed something on the prompt line"
        return None

    async def run(
        self,
        command: str,
        *,
        timeout: float = 300,
        sudo_password: str | None = None,
        wait_idle: float = 20,
        wait: bool = True,
    ) -> RunResult:
        """
        Type `command` into the terminal and wait for it to finish (modes `marks` and `prompt`).
        `wait=False` (mode `marks` only) types it and returns at once: the command goes on in the
        terminal, which stays busy for the agent until its prompt is back.
        """
        command = command.strip("\n")
        async with self.run_lock:
            deadline = time.monotonic() + wait_idle
            while (why := self.busy_reason()) is not None:
                if time.monotonic() >= deadline:
                    raise TerminalBusy(
                        f"The terminal is busy: {why}. Try again in a moment, or ask the operator."
                    )
                await asyncio.sleep(0.1)
            run = self.run_state = Run(command, sudo_password)
            if self.typed:  # a stray key or two: clear the line (End, then kill backwards)
                self._send(b"\x05\x15")
                self.typed = 0
            if self.mode == "prompt":
                if not wait:
                    self.run_state = None
                    raise TerminalError(
                        "A network device's terminal runs one line at a time: wait=False works "
                        "in a bash or zsh terminal only."
                    )
                return await self._run_lines(run, timeout)
            if "\n" in command:  # one entry for the shell, shown as typed
                self._send(b"\x1b[200~" + command.encode() + b"\x1b[201~\r")
            else:
                self._send(command.encode() + b"\r")
            if not wait:  # `feed` ends the run when the prompt comes back, whoever waits or not
                return RunResult(stdout="", exit_status=None, timed_out=False, truncated=False, cwd=self.cwd)
            timed_out = False
            try:
                await asyncio.wait_for(asyncio.shield(run.done), timeout)
            except TimeoutError:
                timed_out = True
                self._send(b"\x03")  # what the operator would do
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(run.done), 5)
            except asyncio.CancelledError:  # the run was stopped: the command must not go on
                self._send(b"\x03")
                raise
            status = run.done.result() if run.done.done() and not timed_out else None
            raw = bytes(run.out)
            if run.sudo_password is not None:
                raw = SUDO_ASKED.sub(b"", raw)
            text = clean_output(raw)
            return RunResult(
                stdout=text[-OUTPUT_LIMIT:],
                exit_status=status,
                timed_out=timed_out,
                truncated=run.truncated or len(text) > OUTPUT_LIMIT,
                cwd=self.cwd,
                error=run.error,
            )
