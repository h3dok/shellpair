"use client";

import type { DynamicToolUIPart, ReasoningUIPart, ToolUIPart } from "ai";
import {
  ActivityIcon,
  ArrowRightLeftIcon,
  BrainIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  DownloadIcon,
  FileDiffIcon,
  FilePenLineIcon,
  FileSearchIcon,
  FileTextIcon,
  FlagIcon,
  FolderOpenIcon,
  GlobeIcon,
  HourglassIcon,
  ListChecksIcon,
  ListIcon,
  MessageCircleQuestionIcon,
  NetworkIcon,
  NotebookPenIcon,
  ServerIcon,
  PlugIcon,
  RadarIcon,
  RouteIcon,
  SearchIcon,
  ShieldCheckIcon,
  SquareTerminalIcon,
  TerminalIcon,
  TrashIcon,
  UploadIcon,
  WrenchIcon,
} from "lucide-react";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { ButtonGroup } from "@/components/ui/button-group";
import { Checkbox } from "@/components/ui/checkbox";
import {
  CodeBlock,
  CodeBlockActions,
  CodeBlockContent,
  CodeBlockCopyButton,
} from "@/components/ui/code-block";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Spinner } from "@/components/ui/spinner";
import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceDescription,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "@/components/ui/trace";
import { useMcpServers } from "@/lib/mcp";
import { cn } from "@/lib/utils";

import {
  DiffView,
  EditsView,
  type FileChangeOutput,
  formatBytes,
  parseMcpName,
  type PlanStepView,
  type TransferInput,
  type TransferOutput,
} from "./tool-views";

export type ToolPart = ToolUIPart | DynamicToolUIPart;
/** What the agent does inside a turn, as opposed to what it says. */
export type StepPart = ReasoningUIPart | ToolPart;

type RunCommandInput = { host_id: number; command: string; sudo?: boolean };
type RunCommandOutput = {
  exit_status: number | null;
  timed_out: boolean;
  stdout: string;
  stderr: string;
  output_truncated: boolean;
};



type Status = "running" | "error" | undefined;

export function toolName(part: ToolPart): string {
  return part.type === "dynamic-tool" ? part.toolName : part.type.slice("tool-".length);
}

function commandInput(part: ToolPart): RunCommandInput | undefined {
  const input = part.input as Partial<RunCommandInput> | undefined;
  return toolName(part) === "run_command" && typeof input?.command === "string"
    ? (input as RunCommandInput)
    : undefined;
}

function commandOutput(part: ToolPart): RunCommandOutput | undefined {
  return part.state === "output-available" && commandInput(part)
    ? (part.output as RunCommandOutput)
    : undefined;
}

function isDenied(part: ToolPart): boolean {
  return (
    part.state === "output-denied" ||
    (part.state === "approval-responded" && !part.approval.approved)
  );
}

/** A tool call is running only while the turn streams; a call left open by a stop has failed. */
export function toolStatus(part: ToolPart, streaming: boolean): Status {
  if (isDenied(part)) return undefined;
  if (part.state === "output-error") return "error";
  if (part.state === "output-available") {
    const output = commandOutput(part);
    return output && (output.timed_out || (output.exit_status !== null && output.exit_status !== 0))
      ? "error"
      : undefined;
  }
  // A tool the provider runs (web search) whose result is not attached to the call: not known
  // to have failed.
  if (part.providerExecuted && !streaming) return undefined;
  return streaming ? "running" : "error";
}

const TOOL_LABELS: Record<string, { icon: typeof WrenchIcon; done: string; running: string }> = {
  list_hosts: { icon: ListIcon, done: "Listed hosts", running: "Listing hosts" },
  wait: { icon: HourglassIcon, done: "Waited", running: "Waiting" },
  read_terminal: {
    icon: SquareTerminalIcon,
    done: "Read the terminal",
    running: "Reading the terminal",
  },
  update_host_notes: {
    icon: NotebookPenIcon,
    done: "Updated host notes",
    running: "Updating host notes",
  },
  update_group_description: {
    icon: NotebookPenIcon,
    done: "Updated the group description",
    running: "Updating the group description",
  },
  memory_patch: { icon: BrainIcon, done: "Updated its memory", running: "Updating its memory" },
  request_host: { icon: ServerIcon, done: "Got a host", running: "Asking for a host" },
  ask_user: { icon: MessageCircleQuestionIcon, done: "Asked", running: "Asking" },
  workspace_list: {
    icon: FolderOpenIcon,
    done: "Listed workspace files",
    running: "Listing workspace files",
  },
  workspace_read: { icon: FileTextIcon, done: "Read a workspace file", running: "Reading a file" },
  workspace_write: {
    icon: FileTextIcon,
    done: "Wrote a workspace file",
    running: "Writing a file",
  },
  workspace_patch: {
    icon: FileDiffIcon,
    done: "Edited a workspace file",
    running: "Editing a workspace file",
  },
  read_file: { icon: FileSearchIcon, done: "Read", running: "Reading" },
  write_file: { icon: FilePenLineIcon, done: "Wrote", running: "Writing" },
  patch_file: { icon: FileDiffIcon, done: "Edited", running: "Editing" },
  get_file: { icon: DownloadIcon, done: "Downloaded", running: "Downloading" },
  put_file: { icon: UploadIcon, done: "Uploaded", running: "Uploading" },
  transfer: { icon: ArrowRightLeftIcon, done: "Copied", running: "Copying" },
  notes_list: { icon: FolderOpenIcon, done: "Listed the notes", running: "Listing the notes" },
  notes_read: { icon: FileTextIcon, done: "Read a note", running: "Reading a note" },
  notes_search: { icon: FileSearchIcon, done: "Searched the notes", running: "Searching the notes" },
  notes_write: { icon: FilePenLineIcon, done: "Wrote a note", running: "Writing a note" },
  notes_patch: { icon: FileDiffIcon, done: "Edited a note", running: "Editing a note" },
  notes_move: { icon: ArrowRightLeftIcon, done: "Moved a note", running: "Moving a note" },
  notes_delete: { icon: FileTextIcon, done: "Deleted a note", running: "Deleting a note" },
  // Conversations from before the sandbox became the notes.
  sandbox_list: { icon: FolderOpenIcon, done: "Listed the sandbox", running: "Listing the sandbox" },
  sandbox_read: { icon: FileTextIcon, done: "Read a sandbox file", running: "Reading a sandbox file" },
  sandbox_write_text: {
    icon: FileTextIcon,
    done: "Wrote a sandbox file",
    running: "Writing a sandbox file",
  },
  sandbox_delete: {
    icon: FileTextIcon,
    done: "Deleted a sandbox file",
    running: "Deleting a sandbox file",
  },
  update_plan: { icon: ListChecksIcon, done: "Updated the plan", running: "Updating the plan" },
  plan_checkpoint: { icon: FlagIcon, done: "Checkpoint approved", running: "Asking for a checkpoint" },
  clean_backups: { icon: TrashIcon, done: "Cleaned backups", running: "Cleaning backups" },
  web_search: { icon: SearchIcon, done: "Searched the web", running: "Searching the web" },
  web_fetch: { icon: GlobeIcon, done: "Read a web page", running: "Reading a web page" },
  ping: { icon: ActivityIcon, done: "Pinged", running: "Pinging" },
  traceroute: { icon: RouteIcon, done: "Traced the route to", running: "Tracing the route to" },
  dns_lookup: { icon: SearchIcon, done: "Looked up", running: "Looking up" },
  port_scan: { icon: RadarIcon, done: "Scanned the ports of", running: "Scanning the ports of" },
  network_scan: { icon: NetworkIcon, done: "Scanned the network", running: "Scanning the network" },
  http_check: { icon: GlobeIcon, done: "Checked", running: "Checking" },
  tls_check: { icon: ShieldCheckIcon, done: "Checked the certificate of", running: "Checking the certificate of" },
};

/** The path, query or address a call is about: shown next to the title of its row. */
function subject(part: ToolPart, hostName: (id: number) => string): string {
  const input = (part.input ?? {}) as Record<string, unknown>;
  const str = (key: string) => (typeof input[key] === "string" ? (input[key] as string) : "");
  const host = typeof input.host_id === "number" ? hostName(input.host_id) : "";
  switch (toolName(part)) {
    case "read_file":
    case "write_file":
    case "patch_file":
      return [str("path"), host].filter(Boolean).join(" · ");
    case "request_host":
    case "update_host_notes":
      return host;
    case "ask_user": {
      const questions = (Array.isArray(input.questions) ? input.questions : []) as Question[];
      return [questions[0]?.question, questions.length > 1 && `+${questions.length - 1}`]
        .filter(Boolean)
        .join(" ");
    }
    case "clean_backups":
      return [
        host,
        typeof input.older_than_days === "number" ? `older than ${input.older_than_days} days` : "all",
      ]
        .filter(Boolean)
        .join(" · ");
    case "get_file":
      return [str("remote_path"), host].filter(Boolean).join(" · ");
    case "put_file":
      return [str("remote_path"), host].filter(Boolean).join(" · ");
    case "transfer": {
      const t = input as Partial<TransferInput>;
      const from = typeof t.src_host_id === "number" ? hostName(t.src_host_id) : "";
      const to = typeof t.dst_host_id === "number" ? hostName(t.dst_host_id) : "";
      const n = t.paths?.length ?? 0;
      return `${n} ${n === 1 ? "path" : "paths"} · ${from} → ${to}`;
    }
    case "workspace_read":
    case "workspace_write":
    case "workspace_patch":
      return str("path");
    case "notes_search":
      return str("query");
    case "notes_move":
      return `${str("src")} → ${str("dst")}`;
    case "notes_list":
    case "notes_read":
    case "notes_write":
    case "notes_patch":
    case "notes_delete":
    case "sandbox_read":
    case "sandbox_write_text":
    case "sandbox_delete":
    case "sandbox_list":
      return str("path");
    case "wait": {
      const seconds = typeof input.seconds === "number" ? `${input.seconds} s` : "";
      return [seconds, str("reason")].filter(Boolean).join(" · ");
    }
    case "web_search":
      return str("query");
    case "web_fetch":
    case "http_check":
      return str("url");
    case "ping":
    case "traceroute":
      return str("target");
    case "port_scan":
      return [str("target"), str("ports")].filter(Boolean).join(" · ");
    case "network_scan":
      return str("network");
    case "dns_lookup":
      return [str("name"), str("record_type"), str("server") && `@${str("server")}`]
        .filter(Boolean)
        .join(" · ");
    case "tls_check":
      return [str("host"), typeof input.port === "number" ? String(input.port) : ""]
        .filter(Boolean)
        .join(" · ");
    case "plan_checkpoint":
      return str("step_id");
    default:
      return "";
  }
}

/** The detail a finished call adds to its row, e.g. "+3 −1 · backed up". */
function outcome(part: ToolPart): string {
  if (part.state !== "output-available") return "";
  const out = (part.output ?? {}) as Record<string, unknown>;
  switch (toolName(part)) {
    case "write_file":
    case "patch_file": {
      const o = out as FileChangeOutput;
      if (o.changed === false) return "no changes";
      const lines = (o.diff ?? "").split("\n");
      const plus = lines.filter((l) => l.startsWith("+") && !l.startsWith("+++")).length;
      const minus = lines.filter((l) => l.startsWith("-") && !l.startsWith("---")).length;
      return [
        o.created ? "new file" : `+${plus} −${minus}`,
        o.backup_path && "backed up",
        o.atomic === false && "not atomic",
      ]
        .filter(Boolean)
        .join(" · ");
    }
    case "transfer": {
      const o = out as TransferOutput;
      return o.ok === false ? "" : `${o.files ?? 0} files · ${formatBytes(o.bytes)}`;
    }
    case "clean_backups": {
      const n = typeof out.removed_count === "number" ? out.removed_count : 0;
      return `${n} removed · ${formatBytes(typeof out.bytes_freed === "number" ? out.bytes_freed : undefined)}`;
    }
    case "get_file":
    case "put_file":
      return formatBytes(typeof out.bytes === "number" ? out.bytes : undefined);
    case "ask_user":
      return ((Array.isArray(out.answers) ? out.answers : []) as { answer: string | string[] }[])
        .map((a) => [a.answer].flat().join(", ") || "—")
        .join(" · ");
    case "update_plan": {
      // Where the plan stood at this point of the conversation.
      const steps = (Array.isArray(out.plan) ? out.plan : []) as PlanStepView[];
      const counted = steps.filter((s) => s.status !== "skipped");
      return counted.length
        ? `${counted.filter((s) => s.status === "done").length}/${counted.length}`
        : "";
    }
    default:
      return "";
  }
}

function pretty(value: unknown): string {
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2) ?? "";
  } catch {
    return String(value);
  }
}

/** The agent's thinking: open while it streams, folded away once it is done. */
function ReasoningRow({ part }: { part: ReasoningUIPart }) {
  const [open, setOpen] = useState<boolean>();
  const running = part.state === "streaming";

  return (
    <TraceCollapsible open={open ?? running} onOpenChange={setOpen}>
      <TraceCollapsibleTrigger>
        <TraceLine status={running ? "running" : undefined}>
          <TraceIcon>{running ? <Spinner /> : <BrainIcon />}</TraceIcon>
          <TraceTitle>{running ? "Thinking" : "Thought"}</TraceTitle>
        </TraceLine>
      </TraceCollapsibleTrigger>
      <TraceCollapsibleContent className="text-xs whitespace-pre-wrap">
        {part.text.trim()}
      </TraceCollapsibleContent>
    </TraceCollapsible>
  );
}

/** A command on a host: the command line as the row, its output inside. */
function CommandRow({
  part,
  input,
  status,
  hostName,
}: {
  part: ToolPart;
  input: RunCommandInput;
  status: Status;
  hostName: (id: number) => string;
}) {
  const lines = input.command.trim().split("\n");
  const output = commandOutput(part);
  const denied = isDenied(part);
  const text = output ? [output.stdout, output.stderr].filter(Boolean).join("\n").trimEnd() : "";
  const verb = denied
    ? "Denied"
    : status === "running"
      ? "Running"
      : output
        ? output.timed_out
          ? "Timed out"
          : "Ran"
        : "Failed to run";
  const details = [
    hostName(input.host_id),
    input.sudo && "sudo",
    output &&
      !output.timed_out &&
      output.exit_status !== null && // devices report none
      output.exit_status !== 0 &&
      `exit ${output.exit_status}`,
    output?.output_truncated && "truncated",
  ].filter(Boolean);

  return (
    <TraceCollapsible>
      <TraceCollapsibleTrigger>
        <TraceLine status={status}>
          <TraceIcon>
            <TerminalIcon />
          </TraceIcon>
          <TraceTitle>
            {verb} <span className="font-mono text-[0.6875rem]">{lines[0]}</span>
            {lines.length > 1 && " …"}
          </TraceTitle>
          <TraceDescription>{details.join(" · ")}</TraceDescription>
        </TraceLine>
      </TraceCollapsibleTrigger>
      <TraceCollapsibleContent className="flex flex-col gap-2">
        <CodeBlock size="sm">
          <CodeBlockActions>
            <CodeBlockCopyButton value={input.command} />
          </CodeBlockActions>
          <CodeBlockContent wrap className="max-h-40">
            {input.command}
          </CodeBlockContent>
        </CodeBlock>
        {part.state === "output-error" ? (
          <CodeBlock size="sm" variant="destructive">
            <CodeBlockContent wrap className="max-h-64">
              {part.errorText}
            </CodeBlockContent>
          </CodeBlock>
        ) : (
          text && (
            <CodeBlock size="sm">
              <CodeBlockContent className="max-h-64">{text}</CodeBlockContent>
            </CodeBlock>
          )
        )}
      </TraceCollapsibleContent>
    </TraceCollapsible>
  );
}

/** The tools whose finished call has a body of its own (`Details`). */
const RICH_TOOLS = [
  "write_file",
  "patch_file",
  "transfer",
  "memory_patch",
  "update_host_notes",
  "update_group_description",
];

/** The body of a finished call, when it is more than the raw input and output. */
function Details({ part }: { part: ToolPart }) {
  const name = toolName(part);
  const output = part.state === "output-available" ? (part.output as Record<string, unknown>) : undefined;
  if ((name === "write_file" || name === "patch_file") && output) {
    const { diff, backup_path } = output as FileChangeOutput;
    return (
      <>
        {diff ? <DiffView diff={diff} /> : <p className="text-sm text-muted-foreground">No changes.</p>}
        {backup_path && (
          <p className="font-mono text-xs text-muted-foreground">Backup: {backup_path}</p>
        )}
      </>
    );
  }
  if (name === "memory_patch" && output) {
    return <EditsView edits={(part.input as { edits: { old: string; new: string }[] }).edits} />;
  }
  if ((name === "update_host_notes" || name === "update_group_description") && output) {
    return (
      <CodeBlock size="sm">
        <CodeBlockContent wrap className="max-h-64">
          {(part.input as { text: string }).text || "(cleared)"}
        </CodeBlockContent>
      </CodeBlock>
    );
  }
  if (name === "transfer" && output) {
    const o = output as TransferOutput;
    const skipped = (o.skipped ?? []).map((s) => (typeof s === "string" ? s : `${s.path}: ${s.reason}`));
    return (
      <div className="flex flex-col gap-1 text-sm">
        {o.error && <p className="text-destructive">{o.error}</p>}
        {o.dst_dir && <p className="font-mono text-xs text-muted-foreground">→ {o.dst_dir}</p>}
        {(o.copied ?? []).length > 0 && (
          <CodeBlock size="sm">
            <CodeBlockContent className="max-h-40">{(o.copied ?? []).join("\n")}</CodeBlockContent>
          </CodeBlock>
        )}
        {skipped.length > 0 && (
          <CodeBlock size="sm">
            <CodeBlockContent className="max-h-32">{`Skipped:\n${skipped.join("\n")}`}</CodeBlockContent>
          </CodeBlock>
        )}
      </div>
    );
  }
  return null;
}

/** Any other tool: what it was asked and what it answered. */
function ToolRow({
  part,
  status,
  hostName,
}: {
  part: ToolPart;
  status: Status;
  hostName: (id: number) => string;
}) {
  const name = toolName(part);
  const servers = useMcpServers().data;
  const mcp = parseMcpName(name, servers?.map((s) => s.name));
  const label = TOOL_LABELS[name];
  const Icon = mcp ? PlugIcon : (label?.icon ?? WrenchIcon);
  const shown = mcp ? `${mcp.server} · ${mcp.tool}` : name;
  const title = isDenied(part)
    ? name === "ask_user"
      ? "Skipped the questions"
      : `Denied ${shown}`
    : status === "running"
      ? (label?.running ?? `Running ${shown}`)
      : status === "error"
        ? `Failed: ${shown}`
        : (label?.done ?? `Used ${shown}`);
  const detail = [subject(part, hostName), outcome(part)].filter(Boolean).join(" · ");
  const hasInput = part.input != null && Object.keys(part.input as object).length > 0;
  const rich = !isDenied(part) && RICH_TOOLS.includes(name);

  return (
    <TraceCollapsible>
      <TraceCollapsibleTrigger>
        <TraceLine status={status}>
          <TraceIcon>
            <Icon />
          </TraceIcon>
          <TraceTitle>{title}</TraceTitle>
          {detail && <TraceDescription>{detail}</TraceDescription>}
        </TraceLine>
      </TraceCollapsibleTrigger>
      <TraceCollapsibleContent className="flex flex-col gap-2">
        {rich && <Details part={part} />}
        {hasInput && !(rich && part.state === "output-available") && (
          <CodeBlock size="sm">
            <CodeBlockContent wrap className="max-h-40">
              {pretty(part.input)}
            </CodeBlockContent>
          </CodeBlock>
        )}
        {part.state === "output-available" && !rich && (
          <CodeBlock size="sm">
            <CodeBlockContent wrap className="max-h-64">
              {pretty(part.output)}
            </CodeBlockContent>
          </CodeBlock>
        )}
        {part.state === "output-error" && (
          <CodeBlock size="sm" variant="destructive">
            <CodeBlockContent wrap className="max-h-64">
              {part.errorText}
            </CodeBlockContent>
          </CodeBlock>
        )}
      </TraceCollapsibleContent>
    </TraceCollapsible>
  );
}

type StepProps = { streaming: boolean; hostName: (id: number) => string };

function StepRow({ part, streaming, hostName }: StepProps & { part: StepPart }) {
  if (part.type === "reasoning") return <ReasoningRow part={part} />;
  const status = toolStatus(part, streaming);
  const input = commandInput(part);
  return input ? (
    <CommandRow part={part} input={input} status={status} hostName={hostName} />
  ) : (
    <ToolRow part={part} status={status} hostName={hostName} />
  );
}

const stepKey = (part: StepPart, index: number) =>
  part.type === "reasoning" ? `reasoning-${index}` : part.toolCallId;

/** Service lines (steps, "Thinking") are quieter than the reply: smaller text and icons. */
export const TRACE_SMALL =
  "[&_[data-slot=trace-line]]:text-xs [&_[data-slot=trace-icon]]:size-3.5 [&_[data-slot=trace-icon]_svg]:size-3.5";

/** Runs of this many steps or more fold into one summary line once they are done. */
const SUMMARY_FROM = 2;

/** "Ran 3 commands, used 2 tools" for a folded run; a lone thought is just "Thought". */
function summaryTitle(steps: StepPart[]): string {
  const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const tools = steps.filter((part): part is ToolPart => part.type !== "reasoning");
  const commands = tools.filter((part) => commandInput(part)).length;
  const others = tools.length - commands;
  const parts = [
    commands > 0 && `${others > 0 ? "ran" : "Ran"} ${plural(commands, "command")}`,
    others > 0 && `${commands > 0 ? "used" : "Used"} ${plural(others, "tool")}`,
  ].filter(Boolean);
  return parts.length ? parts.join(", ") : "Thought";
}

/**
 * The steps the agent took between two pieces of text. A long run is a single line ("Worked
 * through 6 steps") that expands into the steps; it stays open while the agent is still at it.
 */
export function AgentSteps({
  steps,
  streaming,
  active,
  hostName,
}: StepProps & {
  steps: StepPart[];
  /** Whether these are the steps the agent is working on right now. */
  active: boolean;
}) {
  const [open, setOpen] = useState<boolean>();
  const rows = steps.map((part, index) => (
    <StepRow
      key={stepKey(part, index)}
      part={part}
      streaming={streaming}
      hostName={hostName}
    />
  ));
  if (steps.length < SUMMARY_FROM) return <Trace className={TRACE_SMALL}>{rows}</Trace>;

  const running = streaming && active;
  const tools = steps.filter((part) => part.type !== "reasoning");
  const failed = tools.filter((part) => toolStatus(part, streaming) === "error").length;
  // A failed probe is routine for an admin agent, so the summary stays neutral and only counts it.
  const status: Status = running ? "running" : undefined;

  return (
    <Trace className={TRACE_SMALL}>
      <TraceCollapsible open={open ?? running} onOpenChange={setOpen}>
        <TraceCollapsibleTrigger>
          <TraceLine status={status}>
            <TraceTitle>
              {running ? "Working" : summaryTitle(steps)}
              {!running && failed > 0 && ` (${failed} failed)`}
            </TraceTitle>
          </TraceLine>
        </TraceCollapsibleTrigger>
        <TraceCollapsibleContent keepMounted>
          <Trace>{rows}</Trace>
        </TraceCollapsibleContent>
      </TraceCollapsible>
    </Trace>
  );
}

/**
 * A tool call waiting for the operator, in the conversation: only that the agent waits. The
 * question itself is above the composer (`ToolQuestion`, `ToolConfirm`).
 */
export function ToolApproval({
  part,
  hostName,
}: {
  part: ToolPart;
  hostName: (id: number) => string;
}) {
  const servers = useMcpServers().data;
  const question = toolName(part) === "ask_user";
  const { Icon } = describeApproval(part, hostName, servers?.map((s) => s.name));
  const WaitIcon = question ? MessageCircleQuestionIcon : Icon;
  return (
    <Trace className={TRACE_SMALL}>
      <TraceLine status="running">
        <TraceIcon>
          <WaitIcon />
        </TraceIcon>
        <TraceTitle>{question ? "Waiting for your answers" : "Waiting for your go-ahead"}</TraceTitle>
      </TraceLine>
    </Trace>
  );
}

/**
 * An approval as a plain question above the composer, where the plan is: what the agent wants to
 * do, the evidence for it (the command, the diff, its reason) and the two answers.
 */
export function ToolConfirm({
  part,
  hostName,
  stepText,
  onAnswer,
}: {
  part: ToolPart;
  hostName: (id: number) => string;
  /** The text of a step of the plan, by its id (for a checkpoint). */
  stepText: (id: string) => string | undefined;
  onAnswer: (approved: boolean) => void;
}) {
  const servers = useMcpServers().data;
  const names = servers?.map((s) => s.name);
  const { title, Icon, body, no, yes } = describeApproval(part, hostName, names, stepText);
  return (
    <div
      role="group"
      aria-label="Approval needed"
      className="mx-10 flex shrink-0 flex-col gap-3 rounded-lg border p-3 text-sm"
    >
      <div className="flex items-start gap-2">
        <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
        <p>{title}</p>
      </div>
      {body}
      <div className="flex justify-end gap-2">
        <Button size="sm" variant="outline" className="min-w-24" onClick={() => onAnswer(false)}>
          {no ?? "Deny"}
        </Button>
        <Button size="sm" className="min-w-24" onClick={() => onAnswer(true)}>
          {yes ?? "Approve"}
        </Button>
      </div>
    </div>
  );
}

/** What the agent says about its request, as plain text under the question. */
const plain = (content: string) => (
  <p className="max-h-32 overflow-y-auto pl-6 whitespace-pre-wrap text-muted-foreground">
    {content}
  </p>
);

/** A row of the question card: an option, or the operator's own answer. */
const OPTION_ROW =
  "flex items-center gap-2 rounded-md px-3 py-2 transition-colors hover:bg-muted/50 has-data-checked:bg-muted";

type Option = { label: string; description?: string };
// Options were plain strings at first: conversations stored then still open.
type Question = { question: string; options?: (Option | string)[]; multiple?: boolean };
/** The value of the row with the operator's own answer in a question with one answer. */
const OWN = "\u0000own";

/**
 * The agent's questions (`ask_user`), one at a time, above the composer like the plan: a header
 * with the place in the list, the question with its options as rows (a radio button for one
 * answer, a checkbox for several; a description under the label) and a field for another answer, Back / Next below and Send on the last one. A question may stay unanswered.
 * A single question with two options is the short form: the two answers as buttons.
 * The answers go back together, as a JSON list in the questions' order (a list of them for a
 * question with several answers).
 */
export function ToolQuestion({ part, onAnswer }: { part: ToolPart; onAnswer: (text: string) => void }) {
  const questions = ((part.input as { questions?: Question[] } | undefined)?.questions ?? []).filter(
    (q) => q && typeof q.question === "string",
  );
  const [index, setIndex] = useState(0);
  const [picked, setPicked] = useState<Record<number, string[]>>({});
  const [own, setOwn] = useState<Record<number, string>>({});
  const ownRef = useRef<HTMLInputElement>(null);
  const question = questions[index];
  if (!question) return null;

  const options = (question.options ?? []).map((o) => (typeof o === "string" ? { label: o } : o));
  const typed = Boolean((own[index] ?? "").trim());
  const mine = picked[index] ?? [];
  const last = index === questions.length - 1;
  const answered = typed || mine.length > 0;
  const toggle = (option: string, on: boolean) => {
    if (question.multiple) {
      const labels = options.map((o) => o.label);
      setPicked({ ...picked, [index]: labels.filter((o) => (o === option ? on : mine.includes(o))) });
    } else {
      setPicked({ ...picked, [index]: on ? [option] : [] });
      setOwn({ ...own, [index]: "" });
    }
  };
  const write = (value: string) => {
    setOwn({ ...own, [index]: value });
    if (!question.multiple && value) setPicked({ ...picked, [index]: [] });
  };
  const send = () =>
    onAnswer(
      JSON.stringify(
        questions.map((q, i) => {
          const all = [...(picked[i] ?? []), (own[i] ?? "").trim()].filter(Boolean);
          return q.multiple ? all : (all[0] ?? "");
        }),
      ),
    );

  // A yes or no: one question with two answers is two buttons, and a click sends it.
  const plain = options.every((o) => !o.description);
  if (questions.length === 1 && options.length === 2 && plain && !question.multiple) {
    return (
      <div
        role="group"
        aria-label="Question from the agent"
        className="mx-10 flex shrink-0 flex-col gap-3 rounded-lg border p-3 text-sm"
      >
        <div className="flex items-start gap-2">
          <MessageCircleQuestionIcon className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
          <p>{question.question}</p>
        </div>
        <div className="flex flex-wrap justify-end gap-2">
          {options.map((option, i) => (
            <Button
              key={option.label}
              size="sm"
              className="min-w-24"
              variant={i === 0 ? "default" : "outline"}
              onClick={() => onAnswer(JSON.stringify([option.label]))}
            >
              {option.label}
            </Button>
          ))}
        </div>
      </div>
    );
  }

  // One answer is a choice (radio buttons), several are checkboxes. Their own answer is one more
  // row, marked for as long as something is written in it.
  const rows = (
    <>
      {options.map((option) => (
        <Label
          key={option.label}
          className={cn(OPTION_ROW, "cursor-pointer items-start leading-snug font-normal")}
        >
          {question.multiple ? (
            <Checkbox
              checked={mine.includes(option.label)}
              onCheckedChange={(on) => toggle(option.label, on)}
            />
          ) : (
            <RadioGroupItem value={option.label} />
          )}
          <span className="flex flex-col gap-1">
            {option.label}
            {option.description && (
              <span className="text-muted-foreground">{option.description}</span>
            )}
          </span>
        </Label>
      ))}
      <div className={cn(OPTION_ROW, "py-0.5")}>
        {question.multiple ? (
          <Checkbox
            aria-label="Your own answer"
            checked={typed}
            onCheckedChange={(on) => (on ? ownRef.current?.focus() : write(""))}
          />
        ) : (
          <RadioGroupItem value={OWN} aria-label="Your own answer" />
        )}
        <Input
          ref={ownRef}
          value={own[index] ?? ""}
          onChange={(e) => write(e.target.value)}
          placeholder="Your own answer"
          aria-label="Your own answer"
          className="border-0 bg-transparent px-0 shadow-none focus-visible:ring-0 dark:bg-transparent"
        />
      </div>
    </>
  );

  return (
    <form
      aria-label="Questions from the agent"
      className="mx-10 flex shrink-0 flex-col gap-3 rounded-lg border p-3 text-sm"
      onSubmit={(e) => {
        e.preventDefault();
        if (last) send();
        else setIndex(index + 1);
      }}
    >
      <div className="flex items-center gap-2">
        <MessageCircleQuestionIcon className="size-4 text-muted-foreground" />
        <span className="font-medium">The agent asks</span>
        {questions.length > 1 && (
          <>
            <span className="ml-auto text-xs text-muted-foreground tabular-nums">
              {index + 1} of {questions.length}
            </span>
            <ButtonGroup>
              <Button
                type="button"
                variant="outline"
                size="icon-xs"
                aria-label="Previous question"
                disabled={index === 0}
                onClick={() => setIndex(index - 1)}
              >
                <ChevronLeftIcon />
              </Button>
              <Button
                type="button"
                variant="outline"
                size="icon-xs"
                aria-label="Next question"
                disabled={last}
                onClick={() => setIndex(index + 1)}
              >
                <ChevronRightIcon />
              </Button>
            </ButtonGroup>
          </>
        )}
      </div>
      <div className="flex flex-col gap-1.5">
        <p className="pb-1">
          {question.question}
          {question.multiple && <span className="text-muted-foreground"> (pick any)</span>}
        </p>
        {question.multiple ? (
          <div className="flex flex-col gap-1.5">{rows}</div>
        ) : (
          <RadioGroup
            className="gap-1.5"
            value={typed ? OWN : (mine[0] ?? "")}
            // A choice is the whole answer: on to the next question (the last one waits for Send).
            onValueChange={(value) => {
              if (value === OWN) return ownRef.current?.focus();
              toggle(value as string, true);
              if (!last) setIndex(index + 1);
            }}
          >
            {rows}
          </RadioGroup>
        )}
      </div>
      <div className="flex items-center justify-between">
        <Button
          type="button"
          variant="outline"
          size="sm"
          className={cn("min-w-24", questions.length === 1 && "invisible")}
          disabled={index === 0}
          onClick={() => setIndex(index - 1)}
        >
          Back
        </Button>
        {/* Going on from a question with no answer is skipping it, and the button says so. */}
        <Button
          type="submit"
          size="sm"
          className="min-w-24"
          variant={last || answered ? "default" : "outline"}
        >
          {last ? "Send" : answered ? "Next" : "Skip"}
        </Button>
      </div>
    </form>
  );
}

const text = (content: string, max = "max-h-48") => (
  <CodeBlock size="sm">
    <CodeBlockContent wrap className={max}>
      {content}
    </CodeBlockContent>
  </CodeBlock>
);

/** The question and the evidence for it: what exactly the operator is asked to allow. */
function describeApproval(
  part: ToolPart,
  hostName: (id: number) => string,
  mcpServers?: string[],
  stepText?: (id: string) => string | undefined,
): {
  title: string;
  Icon: typeof WrenchIcon;
  body: React.ReactNode;
  /** The two answers, when "Deny" / "Approve" do not fit the question. */
  no?: string;
  yes?: string;
} {
  const name = toolName(part);
  const input = (part.input ?? {}) as Record<string, unknown>;
  const str = (key: string) => (typeof input[key] === "string" ? (input[key] as string) : "");
  const host = typeof input.host_id === "number" ? hostName(input.host_id) : "the host";

  const command = commandInput(part);
  if (command) {
    return {
      title: `Run this${command.sudo ? " with sudo" : ""} on ${hostName(command.host_id)}?`,
      Icon: TerminalIcon,
      body: text(command.command),
    };
  }
  switch (name) {
    case "workspace_write":
      return {
        title: `Replace ${str("path")} in the workspace?`,
        Icon: FileTextIcon,
        body: text(str("content")),
      };
    case "workspace_patch":
      return {
        title: `Edit ${str("path")} in the workspace?`,
        Icon: FileDiffIcon,
        body: <EditsView edits={(input.edits as { old: string; new: string }[]) ?? []} />,
      };
    case "write_file":
      return {
        title: `Write ${str("path")} on ${host}?`,
        Icon: FilePenLineIcon,
        body: text(str("content")),
      };
    case "patch_file":
      return {
        title: `Edit ${str("path")} on ${host}?`,
        Icon: FileDiffIcon,
        body: <EditsView edits={(input.edits as { old: string; new: string }[]) ?? []} />,
      };
    case "read_file":
    case "get_file":
      return {
        title: `Read ${str("path") || str("remote_path")} on ${host}?`,
        Icon: FileSearchIcon,
        body: text(
          "This path may hold secrets (keys, passwords, tokens). What the agent reads is sent to the model provider.",
          "max-h-24",
        ),
      };
    case "put_file":
      return {
        title: `Upload to ${str("remote_path")} on ${host}?`,
        Icon: UploadIcon,
        body: text(
          `From the notes: ${str("notes_path") || str("sandbox_path")}\nTo: ${host}:${str("remote_path")}${
            input.overwrite ? "\nOverwrites an existing file." : ""
          }`,
          "max-h-24",
        ),
      };
    case "transfer": {
      const t = input as Partial<TransferInput>;
      const from = typeof t.src_host_id === "number" ? hostName(t.src_host_id) : "?";
      const to = typeof t.dst_host_id === "number" ? hostName(t.dst_host_id) : "?";
      return {
        title: `Copy from ${from} to ${to}?`,
        Icon: ArrowRightLeftIcon,
        body: text(
          `${(t.paths ?? []).map((p) => `${from}:${p}`).join("\n")}\n→ ${to}:${t.dst_dir ?? ""}${
            t.overwrite ? "\nOverwrites files that exist." : ""
          }`,
        ),
      };
    }
    case "request_host":
      return {
        title: `Give the agent access to ${host}?`,
        Icon: ServerIcon,
        body: plain(str("reason")),
        yes: "Allow",
      };
    case "plan_checkpoint": {
      const step = stepText?.(str("step_id"));
      return {
        title: `Continue with ${step ? `"${step}"` : `step ${str("step_id")}`}?`,
        Icon: FlagIcon,
        body: plain(str("summary")),
        no: "Not yet",
        yes: "Continue",
      };
    }
  }
  const mcp = parseMcpName(name, mcpServers);
  if (mcp) {
    return {
      title: `Call ${mcp.tool} on the ${mcp.server} server?`,
      Icon: PlugIcon,
      body: text(pretty(part.input)),
    };
  }
  return { title: `Allow ${name}?`, Icon: TerminalIcon, body: text(pretty(part.input)) };
}
