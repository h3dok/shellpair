"use client";

import { useEffect, useRef, useState } from "react";
import "@xterm/xterm/css/xterm.css";

import { ChevronDown, ChevronUp, X } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from "@/components/ui/input-group";
import { Spinner } from "@/components/ui/spinner";
import { COPIED_SHOWN_MS, CopiedNotice, copyText } from "@/components/workspace/copied-notice";
import { terminalFont } from "@/lib/fonts";
import { getFontSize, useFontSize } from "@/lib/font-size";
import { TERMINAL_THEMES, terminalTheme } from "@/lib/terminal-theme";
import { getResolvedTheme, useResolvedTheme } from "@/lib/theme";
import { useWorkspace } from "@/lib/workspace-store";
import { wsUrl } from "@/lib/ws";

/**
 * `tabId` is the workspace tab (session) id and `terminalId` the terminal's key in it.
 * `autoFocus`: grab keyboard focus when the terminal opens or its tab becomes visible, so the
 * operator can type right away (off when the agent chat is the main thing in the tab).
 */
type Props = {
  tabId: string;
  terminalId: string;
  title: string;
  autoFocus?: boolean;
};

/** The load of the host: percent, percent, load average of a minute. */
type HostLoad = { cpu: number; memory: number; load: number };

type ServerMessage =
  | { type: "session"; host_id: number }
  | { type: "exit"; status: number | null; gone?: boolean }
  | { type: "agent"; state: "running" | "idle"; command: string }
  | { type: "load"; load: HostLoad | null }
  | { type: "error"; message: string };

/**
 * The mounted terminals of each tab, by terminal key: how to type into one (the "type in all
 * terminals" switch of the session bar) and how to open its search from outside (the tile header).
 */
type Handle = {
  type: (data: string) => void;
  search: () => void;
  run: (text: string, enter: boolean) => boolean;
};
const mounted = new Map<string, Map<string, Handle>>();

/** Open the search box of a terminal (also Ctrl+Shift+F inside it). */
export function openTerminalSearch(tabId: string, terminalId: string) {
  mounted.get(tabId)?.get(terminalId)?.search();
}

/**
 * Type a text into a terminal as if it was pasted (bracketed paste when the shell asked for it:
 * a multi-line text reaches it as one input, so a command that reads the terminal does not take
 * the next lines), then Enter unless `enter` is false. With "type in all" on it goes to every
 * terminal of the tab. False when the terminal is not mounted or not connected.
 */
export function runInTerminal(tabId: string, terminalId: string, text: string, enter = true) {
  return mounted.get(tabId)?.get(terminalId)?.run(text, enter) ?? false;
}

/** How long the size must stay unchanged before it is sent to the server. */
const RESIZE_DEBOUNCE_MS = 400;

/**
 * One xterm.js instance + WebSocket per terminal of a tab. The SSH session itself lives in the backend
 * SessionHub: closing the socket (reload, network blip, backend restart) only detaches, and
 * we re-attach by session id. The session is closed only when the tab is closed.
 */
export function TerminalView({ tabId, terminalId, title, autoFocus = true }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<import("@xterm/xterm").Terminal | null>(null);
  const searchRef = useRef<import("@xterm/addon-search").SearchAddon | null>(null);
  const fitRef = useRef<import("@xterm/addon-fit").FitAddon | null>(null);
  const [searchOpen, setSearchOpen] = useState(false);
  // The agent is typing a command into this very terminal: the operator sees it and may interrupt.
  const [agentCommand, setAgentCommand] = useState<string | null>(null);
  const [load, setLoad] = useState<HostLoad | null>(null);
  // Selecting text with the mouse copies it; the notice says so for a moment.
  const [copied, setCopied] = useState(false);
  const autoFocusRef = useRef(autoFocus);
  // The title is only text in a notice: a new name must not reconnect the terminal.
  const titleRef = useRef(title);
  useEffect(() => {
    autoFocusRef.current = autoFocus;
    titleRef.current = title;
  });

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    let disposed = false;
    let cleanup = () => {};

    // xterm touches `window`, so load it client-side only. Wait for the web font too:
    // xterm measures the cell size once, and a fallback font would give wrong metrics.
    const fontFamily = terminalFont.style.fontFamily;
    const fontsReady = Promise.all([
      document.fonts.load(`400 13px ${fontFamily}`),
      document.fonts.load(`700 13px ${fontFamily}`),
    ]).catch(() => undefined);
    Promise.all([
      import("@xterm/xterm"),
      import("@xterm/addon-fit"),
      import("@xterm/addon-search"),
      fontsReady,
    ]).then(
      ([{ Terminal }, { FitAddon }, { SearchAddon }]) => {
        if (disposed) return;
        const term = new Terminal({
          cursorBlink: true,
          fontFamily,
          fontSize: getFontSize("terminal"),
          lineHeight: 1,
          fontWeightBold: "700",
          // xterm's own scrollbar is `overviewRuler.width` wide (14px by default; FitAddon
          // reserves the same width).
          overviewRuler: { width: 6 },
          theme: TERMINAL_THEMES[getResolvedTheme()],
        });
        termRef.current = term;
        const fit = new FitAddon();
        fitRef.current = fit;
        term.loadAddon(fit);
        const search = new SearchAddon();
        term.loadAddon(search);
        searchRef.current = search;
        // Ctrl+F belongs to the shell (readline: one character forward), so search is Ctrl+Shift+F.
        term.attachCustomKeyEventHandler((e) => {
          if (e.type !== "keydown" || !e.ctrlKey || !e.shiftKey || e.code !== "KeyF") return true;
          e.preventDefault();
          setSearchOpen(true);
          return false;
        });
        term.open(el);
        fit.fit();
        // Only a visible terminal may take focus (hidden tabs have zero size).
        const isVisible = () => el.offsetWidth > 0 && el.offsetHeight > 0;
        if (autoFocusRef.current && isVisible()) term.focus();

        const encoder = new TextEncoder();
        const store = useWorkspace.getState;
        let socket: WebSocket | null = null;
        let ended = false; // SSH session finished; Enter starts a new one
        let retry = 0;
        let retryTimer: ReturnType<typeof setTimeout> | undefined;

        const sendJson = (msg: object) => {
          if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(msg));
        };

        // The terminal is the backend's, a pane of the tab under this key: attaching starts it
        // when it is not running, and gets its scrollback when it is (a reload, another device).
        const attach = () =>
          sendJson({
            type: "attach",
            session_id: tabId,
            key: terminalId,
            cols: term.cols,
            rows: term.rows,
          });

        const connect = () => {
          const ws = new WebSocket(wsUrl("/ws/terminal/"));
          ws.binaryType = "arraybuffer";
          socket = ws;
          ws.onopen = () => {
            retry = 0;
            term.reset(); // the server replays the scrollback on attach
            term.writeln(`\x1b[2mConnecting to ${titleRef.current}…\x1b[0m`);
            attach();
          };
          ws.onmessage = (ev) => {
            if (ev.data instanceof ArrayBuffer) {
              term.write(new Uint8Array(ev.data));
              return;
            }
            const msg = JSON.parse(ev.data) as ServerMessage;
            if (msg.type === "session") {
              ended = false;
              term.reset();
              sendJson({ type: "resize", cols: term.cols, rows: term.rows });
            } else if (msg.type === "agent") {
              setAgentCommand(msg.state === "running" ? msg.command : null);
              // The agent types into this terminal: bring its sub-tab to the front (several hosts).
              if (msg.state === "running") store().setActiveTerminal(tabId, terminalId);
            } else if (msg.type === "load") {
              setLoad(msg.load);
            } else if (msg.type === "exit") {
              ended = true;
              setLoad(null);
              setAgentCommand(null);
              term.writeln(
                `\r\n\x1b[2m[${msg.gone ? "session no longer exists" : "session closed"}` +
                  " — press Enter to reconnect]\x1b[0m",
              );
            } else if (msg.type === "error") {
              ended = true;
              term.writeln(`\r\n\x1b[31m${msg.message}\x1b[0m`);
              term.writeln("\x1b[2m[press Enter to retry]\x1b[0m");
            }
          };
          ws.onclose = () => {
            if (disposed || socket !== ws) return;
            setLoad(null);
            // Backend restart / network blip: re-attach with backoff.
            const delay = Math.min(1000 * 2 ** retry++, 15000);
            retryTimer = setTimeout(connect, delay);
          };
        };

        // Keys for the host: this terminal's own, or typed in another one with "type in all" on.
        const type = (data: string) => {
          if (!ended && socket?.readyState === WebSocket.OPEN) socket.send(encoder.encode(data));
        };
        /** What the operator typed: to this terminal, or to all of the tab with "type in all" on. */
        const typed = (data: string) => {
          const all = store().broadcast[tabId] ? mounted.get(tabId) : undefined;
          if (all && all.size > 1) for (const other of all.values()) other.type(data);
          else type(data);
        };
        term.onData((data) => {
          if (ended) {
            if (data === "\r") {
              ended = false;
              term.reset();
              term.writeln(`\x1b[2mConnecting to ${titleRef.current}…\x1b[0m`);
              attach();
            }
            return;
          }
          typed(data);
        });
        const run = (text: string, enter: boolean) => {
          if (ended || socket?.readyState !== WebSocket.OPEN) return false;
          term.paste(text.replace(/\s+$/, "")); // through onData, like a paste from the clipboard
          if (enter) typed("\r");
          term.focus();
          return true;
        };
        const tabHandles = mounted.get(tabId) ?? new Map<string, Handle>();
        mounted.set(tabId, tabHandles);
        const handle: Handle = { type, search: () => setSearchOpen(true), run };
        tabHandles.set(terminalId, handle);
        // Dragging a panel handle changes the size dozens of times a second: the local terminal
        // refits at once, but the server only hears about the size once it stops changing.
        let resizeTimer: ReturnType<typeof setTimeout> | undefined;
        term.onResize(() => {
          clearTimeout(resizeTimer);
          resizeTimer = setTimeout(
            () => sendJson({ type: "resize", cols: term.cols, rows: term.rows }),
            RESIZE_DEBOUNCE_MS,
          );
        });

        // Select = copy, as in a desktop terminal. The button may be released outside the
        // terminal, so the release is awaited on the document, once per press.
        let copiedTimer: ReturnType<typeof setTimeout> | undefined;
        const copySelection = async () => {
          const text = term.getSelection();
          if (!text) return;
          const done = await copyText(text);
          term.focus(); // the http fallback moves focus to its own textarea
          if (!done || disposed) return;
          setCopied(true);
          clearTimeout(copiedTimer);
          copiedTimer = setTimeout(() => setCopied(false), COPIED_SHOWN_MS);
        };
        const onMouseDown = () =>
          document.addEventListener("mouseup", copySelection, { once: true });
        el.addEventListener("mousedown", onMouseDown);

        // Hidden tabs have zero size; refit when the tab becomes visible or the panel resizes.
        let wasVisible = isVisible();
        const observer = new ResizeObserver(() => {
          const visible = isVisible();
          if (visible) fit.fit();
          // Switching back to this terminal: ready to type without a click.
          if (visible && !wasVisible && autoFocusRef.current) term.focus();
          wasVisible = visible;
        });
        observer.observe(el);
        connect();

        cleanup = () => {
          clearTimeout(retryTimer);
          clearTimeout(resizeTimer);
          clearTimeout(copiedTimer);
          el.removeEventListener("mousedown", onMouseDown);
          document.removeEventListener("mouseup", copySelection);
          observer.disconnect();
          // Closing the socket closes nothing: the terminal ends when its pane is closed.
          const ws = socket;
          socket = null;
          ws?.close();
          if (tabHandles.get(terminalId) === handle) tabHandles.delete(terminalId);
          if (tabHandles.size === 0 && mounted.get(tabId) === tabHandles) mounted.delete(tabId);
          termRef.current = null;
          fitRef.current = null;
          searchRef.current = null;
          term.dispose();
        };
      },
    );

    return () => {
      disposed = true;
      cleanup();
    };
  }, [tabId, terminalId]);

  // Follow the text size live: the cell size changes, so the columns and rows are refitted (the
  // server hears about the new size through `onResize`).
  const fontSize = useFontSize("terminal");
  useEffect(() => {
    const term = termRef.current;
    if (!term || term.options.fontSize === fontSize) return;
    term.options.fontSize = fontSize;
    if (containerRef.current && containerRef.current.offsetWidth > 0) fitRef.current?.fit();
  }, [fontSize]);

  const agentTyping = agentCommand !== null;
  // Follow the app theme live, and whose turn it is by the cursor's colour; the terminal itself is never recreated for this.
  const resolved = useResolvedTheme();
  useEffect(() => {
    if (termRef.current) termRef.current.options.theme = terminalTheme(resolved, agentTyping);
  }, [resolved, agentTyping]);

  return (
    <div className="relative h-full w-full">
      <div
        ref={containerRef}
        className="h-full w-full pb-2 pl-2"
        style={{ backgroundColor: TERMINAL_THEMES[resolved].background }}
      />
      <div className="pointer-events-none absolute top-2 right-2 flex max-w-[60%] flex-col items-end gap-1">
        {searchOpen && (
          <TerminalSearch
            find={(text, back, fresh) => {
              // A changed text is looked for from the end again, not from the last match.
              if (fresh) termRef.current?.clearSelection();
              return back ? searchRef.current?.findPrevious(text) : searchRef.current?.findNext(text);
            }}
            onClose={() => {
              setSearchOpen(false);
              searchRef.current?.clearDecorations();
              termRef.current?.clearSelection();
              termRef.current?.focus();
            }}
            onLeave={() => {
              setSearchOpen(false); // the focus goes where the click was
              searchRef.current?.clearDecorations();
            }}
          />
        )}
        {load && !searchOpen && <LoadBadge load={load} />}
        {agentCommand !== null && (
          <Badge
            variant="secondary"
            role="status"
            title={`${agentCommand}\n\nCtrl+C in the terminal interrupts it.`}
            className="max-w-full gap-1.5 border-agent/40 bg-background text-agent"
          >
            <Spinner />
            <span className="truncate">Agent: {agentCommand.split("\n")[0]}</span>
          </Badge>
        )}
      </div>
      <CopiedNotice shown={copied} />
    </div>
  );
}

/** The colour of a percent of CPU or memory: grey, yellow from 70, red from 90. */
function loadColor(percent: number) {
  if (percent >= 90) return "text-destructive";
  if (percent >= 70) return "text-yellow-600 dark:text-yellow-300"; // not the operator's amber
  return undefined;
}

/** The host's load over the terminal's corner; the text under it shows through. */
function LoadBadge({ load }: { load: HostLoad }) {
  return (
    <Badge
      variant="secondary"
      className="max-w-full gap-2 bg-background/60 px-1 text-muted-foreground tabular-nums"
    >
      <span className={loadColor(load.cpu)}>CPU {load.cpu}%</span>
      <span className={loadColor(load.memory)}>RAM {load.memory}%</span>
      <span>load {load.load.toFixed(1)}</span>
    </Badge>
  );
}

/**
 * The search box of a terminal: it looks from the end up as you type, Enter goes one match up,
 * Shift+Enter one down, Esc closes it, and so does a click beside it while it is empty. The match is shown as the terminal's selection.
 */
function TerminalSearch({
  find,
  onClose,
  onLeave,
}: {
  find: (text: string, back: boolean, fresh: boolean) => boolean | undefined;
  onClose: () => void;
  /** A click beside the empty box. */
  onLeave: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [text, setText] = useState("");
  const [missing, setMissing] = useState(false);
  const run = (value: string, back: boolean, fresh = false) =>
    setMissing(!!value && find(value, back, fresh) === false);
  useEffect(() => {
    if (text) return;
    const press = (e: PointerEvent) => {
      if (!box.current?.contains(e.target as Node)) onLeave();
    };
    // Capture: the press counts whatever it lands on does with it.
    document.addEventListener("pointerdown", press, true);
    return () => document.removeEventListener("pointerdown", press, true);
  }, [text, onLeave]);
  return (
    <InputGroup ref={box} className="pointer-events-auto w-64 bg-background dark:bg-background">
      <InputGroupInput
        autoFocus
        placeholder="Find in terminal"
        aria-label="Find in terminal"
        aria-invalid={missing}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          run(e.target.value, true, true);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") run(text, !e.shiftKey);
          else if (e.key === "Escape") onClose();
          else return;
          e.preventDefault();
        }}
      />
      <InputGroupAddon align="inline-end">
        <InputGroupButton
          size="icon-xs"
          aria-label="Previous match"
          title="Previous match (Enter)"
          onClick={() => run(text, true)}
        >
          <ChevronUp />
        </InputGroupButton>
        <InputGroupButton
          size="icon-xs"
          aria-label="Next match"
          title="Next match (Shift+Enter)"
          onClick={() => run(text, false)}
        >
          <ChevronDown />
        </InputGroupButton>
        <InputGroupButton size="icon-xs" aria-label="Close search" title="Close (Esc)" onClick={onClose}>
          <X />
        </InputGroupButton>
      </InputGroupAddon>
    </InputGroup>
  );
}
