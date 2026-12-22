"use client";

import { combine } from "@atlaskit/pragmatic-drag-and-drop/combine";
import {
  dropTargetForElements,
  monitorForElements,
} from "@atlaskit/pragmatic-drag-and-drop/element/adapter";
import { useChat } from "@ai-sdk/react";
import { useQueryClient } from "@tanstack/react-query";
import {
  DefaultChatTransport,
  isToolUIPart,
  lastAssistantMessageIsCompleteWithApprovalResponses,
  type ChatStatus,
  type FileUIPart,
  type UIMessage,
} from "ai";
import {
  BotIcon,
  CircleAlertIcon,
  FileIcon,
  KeyRoundIcon,
  MessageSquarePlusIcon,
  MousePointerClickIcon,
  NotebookTextIcon,
  PencilIcon,
  RefreshCcwIcon,
  ServerIcon,
  ShieldCheckIcon,
  SquareTerminalIcon,
  XIcon,
} from "lucide-react";
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ContextUsage } from "@/components/chat/context-usage";
import { Markdown } from "@/components/chat/markdown";
import { PromptInput } from "@/components/chat/prompt-input";
import { Suggestions as StarterPrompts } from "@/components/chat/suggestions";
import { currentPlan, PlanStrip } from "@/components/session/plan-strip";
import {
  AgentSteps,
  TRACE_SMALL,
  type StepPart,
  type ToolPart,
  ToolApproval,
  ToolConfirm,
  ToolQuestion,
  toolName,
  toolStatus,
} from "@/components/chat/tool-call";
import { AgentNotice, ModelPicker } from "@/components/session/model-picker";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Attachment, AttachmentMedia, AttachmentTrigger } from "@/components/ui/attachment";
import { Badge } from "@/components/ui/badge";
import { Bubble, BubbleContent } from "@/components/ui/bubble";
import { Button } from "@/components/ui/button";
import { CodeBlockCopyButton } from "@/components/ui/code-block";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { Item, ItemContent, ItemDescription, ItemGroup, ItemMedia } from "@/components/ui/item";
import { Message, MessageContent, MessageFooter } from "@/components/ui/message";
import {
  MessageScroller,
  MessageScrollerButton,
  MessageScrollerContent,
  MessageScrollerItem,
  MessageScrollerProvider,
  MessageScrollerViewport,
  useMessageScroller,
} from "@/components/ui/message-scroller";
import { Separator } from "@/components/ui/separator";
import { Spinner } from "@/components/ui/spinner";
import { Suggestion, Suggestions } from "@/components/ui/suggestion";
import { Trace, TraceIcon, TraceLine, TraceTitle } from "@/components/ui/trace";
import { askConfirm } from "@/lib/confirm";
import { type SessionDetail, useUpdateSession } from "@/lib/agent";
import { api, csrfToken } from "@/lib/api";
import type { GroupTree } from "@/lib/api";
import { hostsUnder, treeKey, useHosts } from "@/lib/inventory";
import { cn } from "cn";
import { useSessionEvents } from "@/lib/session-events";
import { splitAttachedNotes } from "@/lib/notes";
import { AGENT_DROP, showPane } from "@/components/session/terminals";
import { NOTE_DRAG } from "@/components/notes/notes-panel";
import { FILE_DRAG, usePanes } from "@/lib/panes";
import { isNoteLeaf, noteLeaf, noteOf } from "@/lib/terminal-layout";
import { fileLeaf, fileOf, useWorkspace } from "@/lib/workspace-store";
import { useShallow } from "zustand/react/shallow";

type Props = {
  session: SessionDetail;
  /** A host's chip was clicked: show its terminal. */
  onHostActivity: (hostId: number) => void;
};

/** The API answers errors as `{"detail": "..."}`; show just the text, with a hint for billing. */
function errorText(error: Error): string {
  let text = error.message || "The agent request failed.";
  try {
    const body = JSON.parse(error.message) as { detail?: unknown };
    if (typeof body.detail === "string") text = body.detail;
  } catch {
    // not JSON: a network error or a provider message, show it as it is
  }
  if (/credit balance is too low/i.test(text)) {
    return (
      "The Anthropic account behind your API key has no API credits. Add credits under Plans & " +
      "Billing in the Claude Console, or save another key in Settings.\n\n" +
      text
    );
  }
  if (/subscription_sharing_usage/i.test(text)) {
    return (
      "The limit of your ChatGPT plan is used up for now. Wait until it resets, or go on with " +
      "another model.\n\n" +
      text
    );
  }
  return text;
}

/**
 * Whether to show "Thinking": the agent is working but nothing on screen says so yet. Streaming
 * text, streaming reasoning and a running tool call each show their own progress.
 */
function isThinking(status: ChatStatus, messages: UIMessage[]): boolean {
  if (status !== "submitted" && status !== "streaming") return false;
  const last = messages.at(-1);
  const part = last?.role === "assistant" ? last.parts.at(-1) : undefined;
  if (!part) return true;
  if (part.type === "text" || part.type === "reasoning") return part.state !== "streaming";
  if (isToolUIPart(part)) return toolStatus(part, true) !== "running";
  return true;
}

const messageText = (message: UIMessage) =>
  message.parts
    .filter((part) => part.type === "text")
    .map((part) => part.text)
    .join("\n\n")
    .trim();

type ImagePart = FileUIPart & { key: string };

/** An agent turn in reading order: what it said, what it did in between, and what it asks. */
type Block =
  | { kind: "text"; key: string; text: string }
  | { kind: "steps"; key: string; steps: StepPart[] }
  | { kind: "approval"; key: string; part: ToolPart }
  | { kind: "compaction"; key: string }
  | { kind: "user"; key: string; message: UIMessage };

/** How the chat works, told on an empty chat that has no hosts (with hosts, the checks are there). */
const HOW_IT_WORKS = [
  { icon: SquareTerminalIcon, text: "Commands run in a terminal you can watch" },
  { icon: ShieldCheckIcon, text: "Dangerous commands wait for your approval" },
  { icon: KeyRoundIcon, text: "The agent never sees saved passwords or keys" },
  { icon: MessageSquarePlusIcon, text: "Send a message while it works to steer it" },
  { icon: ServerIcon, text: "Close the browser and it keeps working" },
  { icon: XIcon, text: "Closing a tab stops the agent and SSH, keeps the chat" },
];

/**
 * Messages the operator sent while the agent was working (backend `runs.steer`): the stream puts
 * them into the answer as a data part, at the point where the agent read them.
 */
function enqueuedMessages(part: UIMessage["parts"][number]): UIMessage[] {
  if (part.type !== "data-enqueued-messages") return [];
  const messages = (part.data as { messages?: UIMessage[] } | undefined)?.messages ?? [];
  return messages.filter((message) => message.role === "user");
}

/** How the agent ends an answer with replies to send with a click (`memory/instructions.md`). */
const REPLIES = /<replies>([\s\S]*?)(?:<\/replies>|$)/g;
const MAX_REPLIES = 3;

/** A text of the agent without its replies, nor the start of the tag while it streams in. */
function withoutReplies(text: string): string {
  const shown = text.replace(REPLIES, "");
  const tail = shown.slice(shown.lastIndexOf("<"));
  return tail.startsWith("<") && "<replies>".startsWith(tail) ? shown.slice(0, -tail.length) : shown;
}

/** The replies the agent offers: only when they end the last message. */
function suggestedReplies(message: UIMessage | undefined): string[] {
  const part = message?.role === "assistant" ? message.parts.at(-1) : undefined;
  if (part?.type !== "text") return [];
  return ([...part.text.matchAll(REPLIES)].at(-1)?.[1] ?? "")
    .split("\n")
    .map((reply) => reply.trim())
    .filter(Boolean)
    .slice(0, MAX_REPLIES);
}

function toBlocks(message: UIMessage): Block[] {
  const blocks: Block[] = [];
  message.parts.forEach((part, i) => {
    // The server summarized the conversation up to here (see backend `compaction.py`): the model
    // sees the summary from now on, the operator still sees everything above this line.
    // The stream announces a compaction twice, first as an empty part: only the finished one counts.
    if (part.type === "data-compaction") {
      const summary = (part.data as { content?: string } | undefined)?.content;
      if (summary) blocks.push({ kind: "compaction", key: `compaction-${i}` });
      return;
    }
    if (part.type === "data-enqueued-messages") {
      enqueuedMessages(part).forEach((message, n) =>
        blocks.push({ kind: "user", key: `user-${i}-${n}`, message }),
      );
      return;
    }
    if (part.type === "text") {
      // Whitespace-only text (models emit "\n\n" between tool calls) would be an empty gap.
      const text = message.role === "assistant" ? withoutReplies(part.text) : part.text;
      if (text.trim()) blocks.push({ kind: "text", key: `text-${i}`, text });
      return;
    }
    // A tool the provider runs (web search) never waits for the operator, whatever a
    // conversation stored before `runs.ui_messages` learned that says.
    if (isToolUIPart(part) && part.state === "approval-requested" && !part.providerExecuted) {
      blocks.push({ kind: "approval", key: part.toolCallId, part });
      return;
    }
    // Thinking is shown only while it happens ("Thinking" with a spinner); once done it is hidden.
    if (part.type === "reasoning" && part.state !== "streaming") return;
    if (part.type !== "reasoning" && !isToolUIPart(part)) return;
    // How older conversations offered replies.
    if (isToolUIPart(part) && toolName(part) === "suggest_replies") return;
    const last = blocks.at(-1);
    if (last?.kind === "steps") last.steps.push(part);
    else blocks.push({ kind: "steps", key: `steps-${i}`, steps: [part] });
  });
  return blocks;
}

/**
 * The thread follows the end of the conversation: a new message of the user scrolls to the bottom
 * (even if they had scrolled up to read) and the answer streams in view. Nothing is pinned to the
 * top, so the reply is never hidden below the fold.
 */
function ScrollToEndOnSend({ messages }: { messages: UIMessage[] }) {
  const { scrollToEnd } = useMessageScroller();
  const last = messages.at(-1);
  const lastId = last?.role === "user" ? last.id : null;
  useEffect(() => {
    if (lastId) scrollToEnd({ behavior: "auto" });
  }, [lastId, scrollToEnd]);
  return null;
}

/** A pasted screenshot in the thread: a thumbnail that opens the full image. */
function ImageAttachment({ part }: { part: FileUIPart }) {
  const name = part.filename ?? "Attached image";
  return (
    <Dialog>
      {/* No card around the picture, like the one in the composer. The focus ring is for the
          keyboard only: a click, or focus coming back from the viewer, lights nothing up. */}
      <Attachment
        orientation="vertical"
        className="border-0 bg-transparent focus-within:ring-0 has-focus-visible:ring-1 has-data-[slot=attachment-media]:p-0"
      >
        <AttachmentMedia variant="image">
          {/* eslint-disable-next-line @next/next/no-img-element -- data: URL from the user's paste */}
          <img src={part.url} alt={name} />
        </AttachmentMedia>
        <DialogTrigger render={<AttachmentTrigger aria-label={`Open ${name}`} />} />
      </Attachment>
      {/* The picture alone, at its own size. The shadow dims the chat around it: a dark
          screenshot would blend into it. A click anywhere or Esc closes. */}
      <DialogContent
        showCloseButton={false}
        className="w-max max-w-none bg-transparent p-0 shadow-[0_0_0_100vmax_rgb(0_0_0/0.6)] ring-0 sm:max-w-none"
      >
        <DialogTitle className="sr-only">{name}</DialogTitle>
        <DialogClose aria-label="Close" className="cursor-zoom-out outline-none">
          {/* eslint-disable-next-line @next/next/no-img-element -- data: URL from the user's paste */}
          <img
            src={part.url}
            alt={name}
            className="max-h-[90vh] max-w-[calc(100vw-2rem)] rounded-md object-contain"
          />
        </DialogClose>
      </DialogContent>
    </Dialog>
  );
}

function UserTurn({ message, onReuse }: { message: UIMessage; onReuse: (text: string) => void }) {
  const { text, notes } = splitAttachedNotes(messageText(message));
  const images: ImagePart[] = message.parts.flatMap((part, i) =>
    part.type === "file" && part.mediaType.startsWith("image/")
      ? [{ ...part, key: `image-${i}` }]
      : [],
  );
  return (
    <Message align="end">
      <MessageContent className="gap-1.5">
        {images.length > 0 && (
          <div data-slot="message-images" className="flex flex-wrap justify-end gap-2">
            {images.map(({ key, ...part }) => (
              <ImageAttachment key={key} part={part} />
            ))}
          </div>
        )}
        {notes.length > 0 && (
          <div className="flex flex-wrap justify-end gap-1">
            {notes.map((path) => (
              <Badge key={path} variant="outline" className="max-w-full font-normal" title={path}>
                <NotebookTextIcon />
                <span className="truncate">{path}</span>
              </Badge>
            ))}
          </div>
        )}
        {text && (
          <Bubble align="end" variant="muted" className="max-w-[90%] *:data-[slot=bubble-content]:bg-you/15">
            <BubbleContent className="whitespace-pre-wrap">{text}</BubbleContent>
          </Bubble>
        )}
        {text && (
          <MessageFooter className="gap-0.5 px-0 opacity-0 transition-opacity group-focus-within/message:opacity-100 group-hover/message:opacity-100">
            <CodeBlockCopyButton value={text} title="Copy" />
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="Edit and send again"
              title="Put this message back in the field"
              onClick={() => onReuse(text)}
            >
              <PencilIcon />
            </Button>
          </MessageFooter>
        )}
      </MessageContent>
    </Message>
  );
}

function AgentTurn({
  message,
  streaming,
  hostName,
  retryable,
  onRetry,
  onReuse,
  continues,
}: {
  message: UIMessage;
  /** The agent's turn goes on in the next message (after an approval): no footer in between. */
  continues?: boolean;
  /** This is the turn the agent is writing right now. */
  streaming: boolean;
  /** Set on the last finished turn: it can be answered again with `onRetry`. */
  retryable?: boolean;
  onRetry: (messageId: string) => void;
  onReuse: (text: string) => void;
  hostName: (id: number) => string;
}) {
  const blocks = toBlocks(message);
  const reply = withoutReplies(messageText(message)).trim();
  return (
    <Message>
      <MessageContent className="gap-3">
        {blocks.map((block, i) => {
          if (block.kind === "text") {
            return (
              <Markdown key={block.key} isAnimating={streaming && i === blocks.length - 1}>
                {block.text}
              </Markdown>
            );
          }
          if (block.kind === "user") {
            return <UserTurn key={block.key} message={block.message} onReuse={onReuse} />;
          }
          if (block.kind === "compaction") {
            return (
              <div
                key={block.key}
                className="flex items-center gap-3 text-xs text-muted-foreground"
                title="The conversation up to here was summarized for the model to save tokens. Everything above stays visible."
              >
                <Separator className="flex-1" />
                Context compacted
                <Separator className="flex-1" />
              </div>
            );
          }
          if (block.kind === "approval") {
            return <ToolApproval key={block.key} part={block.part} hostName={hostName} />;
          }
          return (
            <AgentSteps
              key={block.key}
              steps={block.steps}
              streaming={streaming}
              active={i === blocks.length - 1}
              hostName={hostName}
            />
          );
        })}
        {!streaming && !continues && (reply || retryable) && (
          <MessageFooter className="gap-0.5 px-0 opacity-0 transition-opacity group-focus-within/message:opacity-100 group-hover/message:opacity-100">
            {reply && <CodeBlockCopyButton value={reply} title="Copy the reply" />}
            {retryable && (
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label="Retry"
                title="Answer again: the agent redoes this turn, commands included"
                onClick={() => onRetry(message.id)}
              >
                <RefreshCcwIcon />
              </Button>
            )}
          </MessageFooter>
        )}
      </MessageContent>
    </Message>
  );
}

const MemoUserTurn = memo(UserTurn);
const MemoAgentTurn = memo(AgentTurn);

/**
 * The turns of the conversation. Memoized on purpose: the text being typed lives in `SessionChat`,
 * and without this every keystroke rebuilt every turn of a long conversation (hundreds of steps
 * with code blocks), which made typing lag and load the CPU. It re-renders only when a message,
 * the host names or the retryable turn change, so all its callbacks must be stable.
 */
/** A message with images sent while the agent works: sent when the run ends. */
type Held = { id: number; text: string; files: FileUIPart[] };
let heldId = 0;

const Thread = memo(function Thread({
  messages,
  busy,
  retryId,
  hostIds,
  hostNames,
  onRetry,
  onReuse,
}: {
  messages: UIMessage[];
  busy: boolean;
  retryId: string | null;
  hostIds: number[];
  hostNames: string[];
  onRetry: (messageId: string) => void;
  onReuse: (text: string) => void;
}) {
  // The inventory names a host that is not in the session: one the agent asks for, one that left.
  const inventory = useHosts().data;
  const hostName = useCallback(
    (id: number) => {
      const i = hostIds.indexOf(id);
      return (
        (i >= 0 ? hostNames[i] : undefined) ??
        inventory?.find((h) => h.id === id)?.name ??
        `host #${id}`
      );
    },
    [hostIds, hostNames, inventory],
  );
  const last = messages.at(-1);
  return messages.map((message, index) => (
    <MessageScrollerItem key={message.id} messageId={message.id}>
      {message.role === "user" ? (
        <MemoUserTurn message={message} onReuse={onReuse} />
      ) : (
        <MemoAgentTurn
          message={message}
          continues={messages[index + 1]?.role === "assistant"}
          streaming={busy && message === last}
          hostName={hostName}
          retryable={message.id === retryId}
          onRetry={onRetry}
          onReuse={onReuse}
        />
      )}
    </MessageScrollerItem>
  ));
});

/** The conversation and the composer stay this wide and centred when the chat pane is wider. */
const CHAT_WIDTH = "mx-auto w-full max-w-4xl";

/** The agent's calls that write into the user's notes (`get_file` downloads into them). */
const NOTES_TOOLS = ["notes_write", "notes_patch", "notes_move", "notes_delete", "get_file"];

/**
 * The agent conversation of one session. The agent can only use the session's hosts (enforced
 * by the backend); adding or removing a host here edits that list.
 */
export function SessionChat({ session, onHostActivity }: Props) {
  const chatId = session.id;
  const queryClient = useQueryClient();
  const qc = queryClient;
  const updateSession = useUpdateSession(session.id);
  const openSettings = useWorkspace((s) => s.openSettings);
  // The notes and files the agent is told about (their `noteLeaf` / `fileLeaf` ids): those open
  // in the tab that are not hidden from it, and those given to it without being open.
  const openItems = useWorkspace(
    useShallow((s) => {
      const tab = s.tabs.find((t) => t.id === chatId);
      return [...(tab?.notes ?? []).map(noteLeaf), ...(tab?.files ?? [])].filter(
        (id) => !tab?.hidden?.includes(id),
      );
    }),
  );
  const attached = useWorkspace(
    useShallow((s) => s.tabs.find((t) => t.id === chatId)?.attached ?? []),
  );
  const givenItems = [...attached, ...openItems.filter((id) => !attached.includes(id))];
  const panes = usePanes(chatId);
  /**
   * The "x" of a chip takes the note or file away from the agent: it is given no more, and its
   * pane closes (unsaved text in a file is asked about first).
   */
  const takeBack = async (id: string) => {
    if (openItems.includes(id)) {
      const dirty = useWorkspace.getState().dirtyFiles[id];
      if (
        dirty &&
        !(await askConfirm({
          title: "Discard unsaved changes?",
          description: "What was typed in this file and not saved is lost.",
          confirmLabel: "Discard",
        }))
      ) {
        return;
      }
      void panes.close(id).catch(() => undefined);
    }
    if (attached.includes(id)) void panes.attach(id, false).catch(() => undefined);
  };
  const hostIds = session.host_ids;
  // The inventory names a host that is not in the session yet: one the agent asks for.
  const inventory = useHosts().data;
  const hostName = (id: number) => {
    const i = session.host_ids.indexOf(id);
    return (
      (i >= 0 ? session.host_names[i] : undefined) ??
      inventory?.find((h) => h.id === id)?.name ??
      `host #${id}`
    );
  };

  // The backend holds the conversation and runs the agent; a request carries only the new turn
  // (a message, or the assistant message with the answers to its approvals).
  const transport = useMemo(
    () =>
      new DefaultChatTransport<UIMessage>({
        api: "/api/agent/chat/",
        credentials: "same-origin",
        prepareSendMessagesRequest: ({ id, messages, trigger, messageId, body }) => ({
          body: {
            ...body,
            id,
            messages: messages.slice(-1),
            trigger,
            messageId,
          },
          headers: { "X-CSRFToken": csrfToken() },
        }),
        // `resumeStream`: the stream of the run in progress, from its beginning (204 = none).
        prepareReconnectToStreamRequest: ({ id }) => ({
          api: `/api/agent/chat/${encodeURIComponent(id)}/stream/`,
        }),
      }),
    [],
  );

  const runEnd = useRef<(event: { message: UIMessage; isError: boolean }) => void>(() => {});
  // 409 "busy": another device started a run at the same moment. This copy follows that one.
  const refused = useRef(() => {});
  const {
    messages,
    setMessages,
    sendMessage,
    regenerate,
    resumeStream,
    status,
    stop,
    error,
    addToolApprovalResponse,
  } = useChat({
    id: chatId,
    messages: session.ui_messages,
    transport,
    sendAutomaticallyWhen: lastAssistantMessageIsCompleteWithApprovalResponses,
    // Also refetches this session, which brings its new token usage and run state.
    onFinish: (event) => {
      void queryClient.invalidateQueries({ queryKey: ["sessions"] });
      runEnd.current(event);
    },
    onError: (e) => {
      try {
        if ((JSON.parse(e.message) as { code?: string }).code === "busy") refused.current();
      } catch {
        // not a refusal of the backend
      }
    },
  });

  // --- notes the agent changed ---------------------------------------------------------------
  // When one of its calls that writes into the notes is done, the tree and
  // the open editors read the notes again (an editor takes the new text unless there is unsaved
  // text in it: that one meets the usual conflict at its next save).
  const handled = useRef<Set<string> | null>(null);
  if (handled.current === null) {
    // What was already finished when the chat opened is old news.
    handled.current = new Set(
      messages.flatMap((m) =>
        m.parts.filter((p) => isToolUIPart(p) && p.state === "output-available").map((p) => (p as ToolPart).toolCallId),
      ),
    );
  }
  useEffect(() => {
    const done = messages
      .at(-1)
      ?.parts.filter(
        (p): p is ToolPart =>
          isToolUIPart(p) && p.state === "output-available" && NOTES_TOOLS.includes(toolName(p as ToolPart)),
      );
    const fresh = done?.filter((p) => !handled.current?.has(p.toolCallId)) ?? [];
    if (fresh.length === 0) return;
    for (const p of fresh) handled.current?.add(p.toolCallId);
    void queryClient.invalidateQueries({ queryKey: ["notes"] });
  }, [messages, queryClient]);

  // --- the run is the backend's --------------------------------------------------------------
  // It goes on when this tab is closed and may have been started on another device. This copy
  // follows it: it loads the conversation as the backend holds it (`sync`) and, while a run is
  // going, attaches to its stream from the beginning (`join`).
  const busy = status === "submitted" || status === "streaming";
  const busyRef = useRef(busy);
  useEffect(() => {
    busyRef.current = busy;
  });

  // Text sent while the agent works waits on the backend until the run takes it.
  const [queued, setQueued] = useState<string[]>(session.queued ?? []);

  const syncing = useRef(false);
  const sync = useCallback(async () => {
    if (syncing.current) return;
    syncing.current = true;
    try {
      const detail = await api<SessionDetail>(`/agent/sessions/${chatId}/`);
      if (busyRef.current) return; // a stream of ours started meanwhile: it is the newer truth
      setMessages(detail.ui_messages);
      setQueued(detail.queued);
      queryClient.setQueryData(["sessions", "detail", chatId], detail);
      void queryClient.invalidateQueries({ queryKey: ["sessions", "list"] });
    } catch {
      // offline: the next event or reconnect tries again
    } finally {
      syncing.current = false;
    }
  }, [chatId, queryClient, setMessages]);

  const join = useCallback(async () => {
    await sync(); // the message that started the run is not part of its stream
    if (!busyRef.current) await resumeStream();
  }, [sync, resumeStream]);

  useSessionEvents(chatId, (event) => {
    if (event.type === "panes" || event.type === "hosts") return; // the tab's own business (`SessionTab`)
    if (event.type === "queued") return setQueued(event.items);
    if (event.type === "state") setQueued(event.queued);
    if (busyRef.current) return; // this device is on the stream already
    const state = event.type === "state" ? event.run_state : event.state;
    void (state === "running" ? join() : sync());
  });

  useEffect(() => {
    refused.current = () => void join();
  });

  // --- hosts and folders dropped on the composer ---------------------------------------------
  // A host dragged from the sidebar onto the composer joins the session (the agent may use it,
  // no terminal is opened); a folder brings every host in it and in the folders below. While
  // such a drag is going the composer shows where to drop.
  const dropRef = useRef<HTMLDivElement>(null);
  const [dropState, setDropState] = useState<"idle" | "near" | "over">("idle");
  const [dropNote, setDropNote] = useState("");
  const give = (data: Record<string, unknown>) => {
    const tree = qc.getQueryData<GroupTree>(treeKey(useWorkspace.getState().groupId));
    const ids = data.kind === "node" ? hostsUnder(tree, data.id as number) : [data.id as number];
    const fresh = ids.filter((id) => !hostIds.includes(id));
    setDropNote(
      ids.length === 0
        ? "That folder has no hosts."
        : fresh.length === 0
          ? "The agent already has these hosts."
          : "",
    );
    if (fresh.length > 0) updateSession.mutate({ host_ids: [...hostIds, ...fresh] });
  };
  const giveRef = useRef(give);
  useEffect(() => {
    giveRef.current = give;
  });
  useEffect(() => {
    const el = dropRef.current;
    if (!el) return;
    const mine = (data: Record<string, unknown>) => data.kind === "host" || data.kind === "node";
    return combine(
      dropTargetForElements({
        element: el,
        canDrop: ({ source }) => mine(source.data),
        getData: () => ({ kind: AGENT_DROP }),
        onDragEnter: () => setDropState("over"),
        onDragLeave: () => setDropState("near"),
        onDrop: ({ source }) => giveRef.current(source.data),
      }),
      monitorForElements({
        canMonitor: ({ source }) => mine(source.data),
        onDragStart: () => {
          setDropNote("");
          setDropState("near");
        },
        onDrop: () => setDropState("idle"),
      }),
    );
  }, []);
  // Notes and files are dragged out of their trees natively: the same, by hand. The tree puts
  // the path into the drag while the event passes it, so the window sees what is carried.
  const carries = (e: { dataTransfer: DataTransfer | null }) =>
    !!e.dataTransfer &&
    (e.dataTransfer.types.includes(NOTE_DRAG) || e.dataTransfer.types.includes(FILE_DRAG));
  useEffect(() => {
    const start = (e: DragEvent) => {
      if (!carries(e)) return;
      setDropNote("");
      setDropState("near");
    };
    const end = () => setDropState("idle");
    window.addEventListener("dragstart", start);
    window.addEventListener("dragend", end);
    window.addEventListener("drop", end);
    return () => {
      window.removeEventListener("dragstart", start);
      window.removeEventListener("dragend", end);
      window.removeEventListener("drop", end);
    };
  }, []);
  /** A note or a file dropped on the composer is given to the agent; nothing opens. */
  const dropFromTree = (e: React.DragEvent) => {
    const note = e.dataTransfer.getData(NOTE_DRAG);
    let item = note ? noteLeaf(note) : "";
    if (!item) {
      try {
        const file = JSON.parse(e.dataTransfer.getData(FILE_DRAG)) as { hostId: number; path: string };
        item = fileLeaf(file.hostId, file.path);
      } catch {
        return; // not one of ours
      }
    }
    e.preventDefault();
    setDropState("idle");
    setDropNote(givenItems.includes(item) ? "The agent already has it." : "");
    panes.attach(item, true).catch((error) => setDropNote(errorText(error)));
  };
  const removeHost = (id: number) =>
    updateSession.mutate({ host_ids: hostIds.filter((h) => h !== id) });

  const [input, setInput] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const thinking = isThinking(status, messages);
  const interrupted = !busy && session.run_state === "interrupted";
  const errorMessage = error
    ? errorText(error)
    : interrupted
      ? `The agent was interrupted. ${session.run_error} Tell it to continue when you are ready.`
      : null;
  // Only the last answer can be redone, and not while it waits for an approval: answering the
  // approval is how that turn continues.
  const lastMessage = messages.at(-1);
  const awaitingApproval =
    lastMessage?.role === "assistant" &&
    lastMessage.parts.some(
      (p) => isToolUIPart(p) && p.state === "approval-requested" && !p.providerExecuted,
    );
  const retryId =
    !busy && lastMessage?.role === "assistant" && !awaitingApproval ? lastMessage.id : null;
  // Everything the agent waits for (its questions, an approval) is answered above the composer,
  // not in the conversation.
  const questions =
    lastMessage?.role === "assistant"
      ? lastMessage.parts.flatMap((p) =>
          isToolUIPart(p) && p.state === "approval-requested" && !p.providerExecuted ? [p] : [],
        )
      : [];

  const replies = busy ? [] : suggestedReplies(lastMessage);

  const sessionPlan = session.plan;
  const plan = useMemo(() => currentPlan(messages, sessionPlan ?? []), [messages, sessionPlan]);

  // --- messages sent while the agent works ---------------------------------------------------
  // Text goes to the run in progress (`queued` above): the run reads it before its next step,
  // and one that came too late starts the next run, both on the backend. A message with images
  // cannot be handed over that way: it is held here and sent when the run ends.
  const [held, setHeld] = useState<Held[]>([]);

  const onRunEnd = ({ message, isError }: { message: UIMessage; isError: boolean }) => {
    if (held.length === 0) return;
    const text = held.map((item) => item.text).join("\n\n");
    if (isError) {
      // Nothing runs that could take them: back into the field, the operator decides.
      setInput((current) => [current, text].filter(Boolean).join("\n\n"));
      return setHeld([]);
    }
    // Waiting for an approval: they stay held and go to the run that follows the answer.
    if (message.parts.some((p) => isToolUIPart(p) && p.state === "approval-requested")) return;
    const files = held.flatMap((item) => item.files);
    setHeld([]);
    // After `useChat` has closed this request.
    setTimeout(() => void sendMessage({ text, files }), 0);
  };
  useEffect(() => {
    runEnd.current = onRunEnd;
  });

  const send = (text: string, files: FileUIPart[] = []) => {
    setInput("");
    if (!busy) {
      // A message instead of an answer closes what the agent asked (the backend denies those
      // calls, `runs.start`); its stream is a new answer and says nothing about the old one.
      setMessages((all) =>
        all.map((message, i) =>
          i === all.length - 1 && message.role === "assistant"
            ? {
                ...message,
                parts: message.parts.map((part) =>
                  isToolUIPart(part) && part.state === "approval-requested" && !part.providerExecuted
                    ? ({
                        ...part,
                        state: "output-denied",
                        approval: { ...part.approval, approved: false },
                      } as ToolPart)
                    : part,
                ),
              }
            : message,
        ),
      );
      return void sendMessage({ text, ...(files.length ? { files } : {}) });
    }
    if (files.length > 0) return setHeld((current) => [...current, { id: ++heldId, text, files }]);
    api(`/agent/sessions/${chatId}/steer/`, { method: "POST", body: JSON.stringify({ text }) }).catch(
      // The run ended just now: an ordinary message then.
      () => void sendMessage({ text }),
    );
  };
  // Stop is a request to the backend: closing the stream would leave the run going.
  const stopRun = () => {
    api(`/agent/sessions/${chatId}/stop/`, { method: "POST" }).catch(() => void stop());
  };
  const onApproval = (id: string, approved: boolean, reason?: string) =>
    addToolApprovalResponse({ id, approved, reason });
  const reuse = (text: string) => {
    setInput(text);
    textareaRef.current?.focus();
  };
  // Stable callbacks for the memoized `Thread`: they always call the latest handlers.
  const latest = useRef({ regenerate, reuse });
  useEffect(() => {
    latest.current = { regenerate, reuse };
  });
  const actions = useMemo(
    () => ({
      onRetry: (messageId: string) => {
        void latest.current.regenerate({ messageId });
      },
      onReuse: (text: string) => latest.current.reuse(text),
    }),
    [],
  );

  return (
    <MessageScrollerProvider autoScroll defaultScrollPosition="end">
      <ScrollToEndOnSend messages={messages} />
      <div className="min-h-0 flex-1">
        {messages.length === 0 && !errorMessage ? (
          <div className="h-full overflow-y-auto">
            <Empty className="min-h-full">
              <EmptyHeader>
                <EmptyMedia variant="icon" className="bg-agent/15 text-agent">
                  <BotIcon />
                </EmptyMedia>
                <EmptyTitle>What should I do?</EmptyTitle>
                <EmptyDescription>
                  {hostIds.length > 0
                    ? "The agent works on the hosts listed below, and only on them. Describe the task or pick one of these checks."
                    : "Describe the task. The agent can read and edit your notes; drag a host or a folder of hosts onto the field below if it should work on servers."}
                </EmptyDescription>
              </EmptyHeader>
              {/* The checks are about hosts: without one there is nothing to run them on. */}
              {hostIds.length > 0 ? (
                <EmptyContent className="max-w-2xl">
                  <StarterPrompts disabled={busy} onPick={send} />
                </EmptyContent>
              ) : (
                <EmptyContent>
                  {/* As wide as its longest line, so it sits in the middle under the text. */}
                  <ItemGroup className="w-fit has-data-[size=xs]:gap-0">
                    {HOW_IT_WORKS.map(({ icon: Icon, text }) => (
                      <Item key={text} role="listitem" size="xs" className="py-1">
                        <ItemMedia variant="icon">
                          <Icon />
                        </ItemMedia>
                        <ItemContent>
                          <ItemDescription className="line-clamp-none">{text}</ItemDescription>
                        </ItemContent>
                      </Item>
                    ))}
                  </ItemGroup>
                </EmptyContent>
              )}
            </Empty>
          </div>
        ) : (
          <MessageScroller>
            <MessageScrollerViewport>
              <MessageScrollerContent aria-busy={busy} className={cn("gap-5 px-3 py-4", CHAT_WIDTH)}>
                <Thread
                  messages={messages}
                  busy={busy}
                  retryId={retryId}
                  hostIds={session.host_ids}
                  hostNames={session.host_names}
                  onRetry={actions.onRetry}
                  onReuse={actions.onReuse}
                />
                {[
                  ...queued.map((text, i) => ({ key: `queued-${i}`, text, held: false })),
                  ...held.map((item) => ({ key: `held-${item.id}`, text: item.text, held: true })),
                ].map((item) => (
                  <MessageScrollerItem key={item.key} messageId={item.key}>
                    <Message align="end">
                      <MessageContent className="gap-1">
                        <Bubble align="end" variant="muted" className="max-w-[90%] *:data-[slot=bubble-content]:bg-you/15 opacity-60">
                          <BubbleContent className="whitespace-pre-wrap">
                            {splitAttachedNotes(item.text).text}
                          </BubbleContent>
                        </Bubble>
                        <p className="text-xs text-muted-foreground">
                          {item.held
                            ? "Sent when the agent finishes"
                            : "The agent reads it after its current step"}
                        </p>
                      </MessageContent>
                    </Message>
                  </MessageScrollerItem>
                ))}
                {thinking && (
                  <MessageScrollerItem messageId="thinking">
                    <Trace role="status" aria-live="polite" className={TRACE_SMALL}>
                      <TraceLine status="running">
                        <TraceIcon className="text-agent">
                          <Spinner />
                        </TraceIcon>
                        <TraceTitle>Thinking</TraceTitle>
                      </TraceLine>
                    </Trace>
                  </MessageScrollerItem>
                )}
                {errorMessage && (
                  <MessageScrollerItem messageId="error">
                    <Alert variant="destructive">
                      <CircleAlertIcon />
                      <AlertDescription>
                        <p className="break-words whitespace-pre-line">{errorMessage}</p>
                        {/Settings/.test(errorMessage) && (
                          <Button size="xs" variant="outline" onClick={openSettings}>
                            Open Settings
                          </Button>
                        )}
                      </AlertDescription>
                    </Alert>
                  </MessageScrollerItem>
                )}
              </MessageScrollerContent>
            </MessageScrollerViewport>
            <MessageScrollerButton />
          </MessageScroller>
        )}
      </div>

      <div
        ref={dropRef}
        data-agent-drop
        // The pane around leaves this spot alone for notes and files dragged from the trees.
        data-note-drop
        onDragOver={(e) => {
          if (!carries(e)) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = "move";
          if (dropState !== "over") setDropState("over");
        }}
        onDragLeave={(e) => {
          if (carries(e) && !e.currentTarget.contains(e.relatedTarget as Node | null)) setDropState("near");
        }}
        onDrop={dropFromTree}
        className={cn(
          "relative flex flex-col gap-2 rounded-lg p-2 pt-0 outline-offset-[-2px]",
          CHAT_WIDTH,
          // While a host or folder is dragged the composer is outlined; the pane's own drop
          // mark (its tinted half) stops above it (`data-agent-drop`, see `Pane`).
          dropState !== "idle" && "outline-1",
          dropState === "near" && "outline-dashed outline-foreground/20",
          dropState === "over" && "bg-muted/60 outline-foreground/40",
        )}
      >
        {/* Always there, shown only during a drag: the composer must not jump when one starts. */}
        <p
          role="status"
          aria-hidden={dropState === "idle"}
          className={cn(
            "pt-2 text-center text-xs text-muted-foreground",
            dropState === "idle" && "invisible",
          )}
        >
          Drop it here to give it to the agent
        </p>
        <AgentNotice />
        <PlanStrip plan={plan} running={busy} />
        {questions.length > 0 && (
          // Several calls of one response wait together: the cards scroll, the composer stays.
          <div className="flex max-h-[60vh] flex-col gap-2 overflow-y-auto">
            {questions.map((part) =>
              toolName(part) === "ask_user" ? (
                <ToolQuestion
                  key={part.toolCallId}
                  part={part}
                  onAnswer={(text) => onApproval(part.approval.id, true, text)}
                />
              ) : (
                <ToolConfirm
                  key={part.toolCallId}
                  part={part}
                  hostName={hostName}
                  stepText={(id) => plan.find((s) => s.id === id)?.text}
                  onAnswer={(approved) => onApproval(part.approval.id, approved)}
                />
              ),
            )}
          </div>
        )}
        {replies.length > 0 && (
          <Suggestions
            role="group"
            aria-label="Suggested replies"
            className="flex-wrap justify-center gap-1.5 overflow-x-visible"
          >
            {replies.map((reply) => (
              <Suggestion key={reply} onClick={() => send(reply)}>
                {reply}
              </Suggestion>
            ))}
          </Suggestions>
        )}
        <PromptInput
          value={input}
          onChange={setInput}
          busy={busy}
          onSend={send}
          onStop={stopRun}
          textareaRef={textareaRef}
          trailing={<ContextUsage session={session} />}
          header={
            <div className="flex flex-wrap items-center gap-1" aria-label="What the agent can use">
              {hostIds.length === 0 && givenItems.length === 0 && (
                <span className="flex items-center gap-1.5 px-1 text-xs text-muted-foreground">
                  <MousePointerClickIcon className="size-3.5" />
                  Drag hosts, folders of hosts, notes or files here to give them to the agent
                </span>
              )}
              {dropNote && <span className="px-1 text-xs text-muted-foreground">{dropNote}</span>}
              {hostIds.map((id) => (
                <Badge key={id} variant="secondary" className="pr-0.5">
                  <button
                    type="button"
                    title={`Open the terminal on ${hostName(id)}`}
                    className="rounded-sm outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/50"
                    onClick={() => onHostActivity(id)}
                  >
                    {hostName(id)}
                  </button>
                  <button
                    type="button"
                    aria-label={`Remove ${hostName(id)} from session`}
                    className="rounded-full p-0.5 opacity-60 outline-none hover:opacity-100 focus-visible:ring-2 focus-visible:ring-ring/50"
                    onClick={() => removeHost(id)}
                  >
                    <XIcon className="size-3" />
                  </button>
                </Badge>
              ))}
              {/* The notes and files the agent is told about: given to it, or open in the tab. */}
              {givenItems.map((id) => {
                const note = isNoteLeaf(id);
                const file = note ? null : fileOf(id);
                const path = note ? noteOf(id) : file!.path;
                const where = file ? ` on ${hostName(file.hostId)}` : "";
                const open = openItems.includes(id);
                const name = path.split("/").at(-1);
                return (
                  <Badge key={id} variant="outline" className="pr-0.5">
                    <button
                      type="button"
                      title={
                        open
                          ? `${path}${where}: open in this tab, the agent sees it. Click to show it.`
                          : `${path}${where}: given to the agent. Click to open it in this tab.`
                      }
                      className="flex items-center gap-1 rounded-sm outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/50"
                      onClick={() =>
                        open ? showPane(chatId, id) : void panes.open(id).catch(() => undefined)
                      }
                    >
                      {note ? <NotebookTextIcon className="size-3" /> : <FileIcon className="size-3" />}
                      {name}
                    </button>
                    <button
                      type="button"
                      aria-label={`Take ${name} away from the agent`}
                      title={open ? "Take it away from the agent and close it in this tab" : "Take it away from the agent"}
                      className="rounded-full p-0.5 opacity-60 outline-none hover:opacity-100 focus-visible:ring-2 focus-visible:ring-ring/50"
                      onClick={() => takeBack(id)}
                    >
                      <XIcon className="size-3" />
                    </button>
                  </Badge>
                );
              })}
            </div>
          }
        >
          <ModelPicker session={session} />
        </PromptInput>
      </div>
    </MessageScrollerProvider>
  );
}
