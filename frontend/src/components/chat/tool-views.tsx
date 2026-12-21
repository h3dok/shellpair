"use client";

import { CodeBlock, CodeBlockContent, CodeBlockLine } from "@/components/ui/code-block";

/** Shapes of what the file tools take and return (see apps/agent/files_tools.py). */
export type FileChangeOutput = {
  path?: string;
  changed?: boolean;
  created?: boolean;
  bytes?: number;
  backup_path?: string | null;
  atomic?: boolean;
  owner_changed?: boolean;
  diff?: string;
};

export type TransferInput = {
  src_host_id: number;
  dst_host_id: number;
  paths: string[];
  dst_dir: string;
  overwrite?: boolean;
};

export type TransferOutput = {
  ok?: boolean;
  error?: string | null;
  dst_dir?: string;
  files?: number;
  planned_files?: number;
  bytes?: number;
  copied?: string[];
  skipped?: { path: string; reason: string }[] | string[];
};

export type PlanStepView = {
  id: string;
  text: string;
  status: "pending" | "in_progress" | "done" | "skipped";
  checkpoint?: boolean;
  checkpoint_approved?: boolean;
};

export function formatBytes(n: number | undefined): string {
  if (n == null) return "";
  if (n < 1024) return `${n} B`;
  const units = ["KiB", "MiB", "GiB", "TiB"];
  let value = n / 1024;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[i]}`;
}

/** A unified diff: added lines green, removed lines red, headers and hunks dimmed. */
export function DiffView({ diff, className }: { diff: string; className?: string }) {
  const lines = diff.replace(/\n$/, "").split("\n");
  return (
    <CodeBlock size="sm">
      <CodeBlockContent className={className ?? "max-h-72"}>
        {lines.map((line, i) => {
          const header = line.startsWith("+++") || line.startsWith("---");
          const variant =
            !header && line.startsWith("+")
              ? "added"
              : !header && line.startsWith("-")
                ? "removed"
                : "default";
          return (
            <CodeBlockLine
              key={i}
              variant={variant}
              className={header || line.startsWith("@@") ? "text-muted-foreground" : undefined}
            >
              {line}
            </CodeBlockLine>
          );
        })}
      </CodeBlockContent>
    </CodeBlock>
  );
}

/** What a patch asks for, shown as removed / added lines (before any diff exists). */
export function EditsView({ edits }: { edits: { old: string; new: string }[] }) {
  const lines = edits.flatMap((edit, i) => [
    ...(i > 0 ? ["@@"] : []),
    ...edit.old.split("\n").map((l) => `-${l}`),
    ...edit.new.split("\n").map((l) => `+${l}`),
  ]);
  return <DiffView diff={lines.join("\n")} />;
}

/**
 * `mcp_<server>_<tool>` → the server and tool; undefined for every other tool. A server name may
 * itself contain "_", so the user's server names (longest first) decide where it ends.
 */
export function parseMcpName(
  name: string,
  servers: string[] = [],
): { server: string; tool: string } | undefined {
  for (const server of [...servers].sort((a, b) => b.length - a.length)) {
    const prefix = `mcp_${server}_`;
    if (name.startsWith(prefix) && name.length > prefix.length) {
      return { server, tool: name.slice(prefix.length) };
    }
  }
  const match = /^mcp_([a-z0-9-]{1,20})_(.+)$/.exec(name);
  return match ? { server: match[1], tool: match[2] } : undefined;
}
