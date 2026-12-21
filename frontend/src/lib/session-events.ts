"use client";

import { useEffect, useRef } from "react";

import type { RunState } from "@/lib/agent";
import { wsUrl } from "@/lib/ws";

/**
 * What the backend tells every browser that has a session open (`apps/agent/live.py`). The
 * session is the backend's (its panes, its conversation, the agent run): an event only says that
 * something changed.
 */
export type SessionEvent =
  /** On every (re)connect: where the session stands now. */
  | { type: "state"; run_state: RunState; queued: string[] }
  | { type: "run"; state: RunState }
  /** Messages sent while the agent works that the run has not taken yet. */
  | { type: "queued"; items: string[] }
  /** What is open in the tab changed (another device, or the agent opened a pane). */
  | { type: "panes"; panes: string[]; hidden: string[]; attached: string[] }
  /** The agent got one more host (`request_host`, approved). */
  | { type: "hosts" };

type Handler = (event: SessionEvent) => void;
type Channel = { handlers: Set<Handler>; last?: SessionEvent; close: () => void };

/** One socket per session, however many parts of the tab listen (the tab itself, the chat). */
const channels = new Map<string, Channel>();

function channelOf(sessionId: string): Channel {
  const found = channels.get(sessionId);
  if (found) return found;
  let socket: WebSocket | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let retry = 0;
  let disposed = false;
  const channel: Channel = {
    handlers: new Set(),
    close: () => {
      disposed = true;
      clearTimeout(timer);
      const ws = socket;
      socket = null;
      ws?.close();
    },
  };
  // Reconnects with backoff; every connection starts with a `state` event, so a browser that was
  // cut off learns what it missed.
  const connect = () => {
    const ws = new WebSocket(wsUrl(`/ws/sessions/${encodeURIComponent(sessionId)}/`));
    socket = ws;
    ws.onopen = () => {
      retry = 0;
    };
    ws.onmessage = (ev) => {
      let event: SessionEvent;
      try {
        event = JSON.parse(ev.data as string) as SessionEvent;
      } catch {
        return; // not one of ours
      }
      if (event.type === "state") channel.last = event;
      channel.handlers.forEach((handler) => handler(event));
    };
    ws.onclose = (ev) => {
      // 4401/4404: signed out, or no such session: retrying cannot help.
      if (disposed || socket !== ws || ev.code === 4401 || ev.code === 4404) return;
      timer = setTimeout(connect, Math.min(1000 * 2 ** retry++, 15000));
    };
  };
  connect();
  channels.set(sessionId, channel);
  return channel;
}

/** Listen to the events of one session. A listener that joins late gets the last `state` first. */
export function useSessionEvents(sessionId: string, onEvent: Handler) {
  const handler = useRef(onEvent);
  useEffect(() => {
    handler.current = onEvent;
  });

  useEffect(() => {
    const channel = channelOf(sessionId);
    const listen: Handler = (event) => handler.current(event);
    channel.handlers.add(listen);
    if (channel.last) listen(channel.last);
    return () => {
      channel.handlers.delete(listen);
      if (channel.handlers.size === 0) {
        channel.close();
        channels.delete(sessionId);
      }
    };
  }, [sessionId]);
}
