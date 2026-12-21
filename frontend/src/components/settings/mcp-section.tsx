"use client";

import { CheckCircle2, Loader2, Plug, Plus, Trash2, XCircle } from "lucide-react";
import { useState } from "react";

import { ConfirmDialog, Field, FormDialog, FormError } from "@/components/inventory/dialogs";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { McpDetail } from "@/components/settings/mcp-detail";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { fieldErrors } from "@/lib/inventory";
import {
  type McpServer,
  type McpTestResult,
  describeError,
  testMcpServer,
  useDeleteMcpServer,
  useMcpServers,
  useSaveMcpServer,
} from "@/lib/mcp";

/** External MCP servers (HTTP / SSE) whose tools the agent may use: a list, and a page per server. */
export function McpSection() {
  const servers = useMcpServers();
  const save = useSaveMcpServer();
  const [selected, setSelected] = useState<number | null>(null);
  const [editing, setEditing] = useState<McpServer | "new" | null>(null);
  const [deleting, setDeleting] = useState<McpServer | null>(null);
  const remove = useDeleteMcpServer();
  const current = servers.data?.find((s) => s.id === selected);

  const dialogs = (
    <>
      {editing && (
        <McpDialog server={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} />
      )}
      {deleting && (
        <ConfirmDialog
          title={`Delete ${deleting.name}?`}
          description="The agent loses these tools. The server itself is not touched."
          confirmLabel="Delete"
          onConfirm={async () => {
            await remove.mutateAsync(deleting.id);
            setSelected(null);
          }}
          onClose={() => setDeleting(null)}
        />
      )}
    </>
  );

  if (current) {
    return (
      <>
        <McpDetail
          server={current}
          onBack={() => setSelected(null)}
          onEdit={() => setEditing(current)}
          onDelete={() => setDeleting(current)}
        />
        {dialogs}
      </>
    );
  }

  return (
    <section className="grid gap-3" aria-labelledby="mcp-title">
      <div className="flex items-start gap-3">
        <div className="flex-1">
          <h2 id="mcp-title" className="font-medium">
            MCP servers
          </h2>
          <p className="text-sm text-muted-foreground">
            Connect other systems (a hypervisor, DNS, a ticket tracker) over MCP, HTTP or SSE, and the
            agent can use their tools next to its own. Calls run without asking you, and what a
            server returns is untrusted data: only connect servers you trust.
          </p>
        </div>
        <Button size="sm" onClick={() => setEditing("new")}>
          <Plus /> Add server
        </Button>
      </div>

      {servers.isPending && <p className="text-sm text-muted-foreground">Loading…</p>}
      {servers.isError && (
        <Alert variant="destructive">
          <AlertTitle>Could not load the MCP servers</AlertTitle>
          <AlertDescription className="grid justify-items-start gap-2">
            {describeError(servers.error)}
            <Button size="xs" variant="outline" onClick={() => servers.refetch()}>
              Try again
            </Button>
          </AlertDescription>
        </Alert>
      )}
      {save.isError && !editing && (
        <Alert variant="destructive">
          <AlertTitle>Could not save the server</AlertTitle>
          <AlertDescription>{describeError(save.error)}</AlertDescription>
        </Alert>
      )}
      {servers.data?.length === 0 && (
        <p className="rounded-lg border border-dashed px-4 py-6 text-center text-sm text-muted-foreground">
          No servers yet.
        </p>
      )}
      <ul className="grid gap-2">
        {servers.data?.map((server) => (
          <li key={server.id}>
            <button
              type="button"
              className="flex w-full items-center gap-3 rounded-lg border p-3 text-left outline-none transition-colors hover:bg-muted/50 focus-visible:ring-2 focus-visible:ring-ring/50"
              onClick={() => setSelected(server.id)}
            >
              <Plug className="size-4 shrink-0 text-muted-foreground" />
              <span className="grid min-w-0 flex-1 gap-0.5">
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{server.name}</span>
                  {!server.enabled && <Badge variant="outline">off</Badge>}
                  {server.disabled_tools.length > 0 && (
                    <Badge variant="secondary">{server.disabled_tools.length} tools off</Badge>
                  )}
                </span>
                {server.description && (
                  <span className="truncate text-xs text-muted-foreground">{server.description}</span>
                )}
                <span className="truncate font-mono text-xs text-muted-foreground">{server.url}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
      {dialogs}
    </section>
  );
}

type HeaderRow = { name: string; value: string; stored: boolean };

function McpDialog({ server, onClose }: { server?: McpServer; onClose: () => void }) {
  const save = useSaveMcpServer();
  const [name, setName] = useState(server?.name ?? "");
  const [description, setDescription] = useState(server?.description ?? "");
  const [url, setUrl] = useState(server?.url ?? "");
  const [rows, setRows] = useState<HeaderRow[]>(
    server?.headers.map((h) => ({ name: h.name, value: "", stored: true })) ?? [],
  );
  const [test, setTest] = useState<McpTestResult | "pending" | null>(null);
  const errors = fieldErrors(save.error);

  /** A blank value on a stored header means "keep it". Rows without a name are ignored. */
  const headers = () =>
    Object.fromEntries(rows.filter((r) => r.name.trim()).map((r) => [r.name.trim(), r.value]));
  const setRow = (i: number, patch: Partial<HeaderRow>) =>
    setRows((all) => all.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  const runTest = async () => {
    setTest("pending");
    try {
      setTest(await testMcpServer({ id: server?.id, url, headers: headers() }));
    } catch {
      setTest({ ok: false, message: "The test request failed.", tools: [], server: null });
    }
  };
  const tools = typeof test === "object" && test?.ok ? test.tools : [];

  return (
    <FormDialog
      title={server ? `Edit ${server.name}` : "Add MCP server"}
      description="Streamable HTTP or SSE servers only. Header values are stored encrypted and never shown again."
      onClose={onClose}
      pending={save.isPending}
      submitLabel={server ? "Save" : "Add"}
      onSubmit={() =>
        save.mutate(
          {
            id: server?.id,
            name,
            description,
            url,
            enabled: server?.enabled ?? true,
            headers: headers(),
          },
          { onSuccess: onClose },
        )
      }
      extraActions={
        <Button type="button" variant="outline" onClick={runTest} disabled={!url.trim() || test === "pending"}>
          {test === "pending" && <Loader2 className="animate-spin" />}
          Test
        </Button>
      }
    >
      <Field
        id="mcp-name"
        label="Name"
        error={errors.name}
        hint="Lowercase letters, digits, - and _. The tools are named mcp_<name>_<tool>."
      >
        <Input
          id="mcp-name"
          value={name}
          maxLength={20}
          placeholder="dns"
          onChange={(e) => setName(e.target.value)}
        />
      </Field>
      <Field
        id="mcp-description"
        label="What it is for"
        error={errors.description}
        hint="The agent reads this line, with the tool names, to decide when to load the server; its tools are not in its context until it does."
      >
        <Input
          id="mcp-description"
          value={description}
          maxLength={200}
          placeholder="Plausible Analytics: traffic and conversions of our sites"
          onChange={(e) => setDescription(e.target.value)}
        />
      </Field>
      <Field id="mcp-url" label="URL" error={errors.url}>
        <Input
          id="mcp-url"
          value={url}
          className="font-mono"
          placeholder="https://mcp.example.com/mcp"
          onChange={(e) => setUrl(e.target.value)}
        />
      </Field>

      <div className="grid gap-1.5">
        <span className="text-sm font-medium">Headers</span>
        {rows.map((row, i) => (
          <div key={i} className="flex gap-2">
            <Input
              aria-label="Header name"
              value={row.name}
              placeholder="Authorization"
              disabled={row.stored}
              onChange={(e) => setRow(i, { name: e.target.value })}
            />
            <Input
              aria-label={`Value of ${row.name || "header"}`}
              type="password"
              autoComplete="off"
              value={row.value}
              placeholder={
                row.stored
                  ? "Stored; type to replace"
                  : row.name.toLowerCase() === "authorization"
                    ? "Bearer <token>"
                    : "Value"
              }
              onChange={(e) => setRow(i, { value: e.target.value })}
            />
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              aria-label="Remove header"
              onClick={() => setRows((all) => all.filter((_, j) => j !== i))}
            >
              <Trash2 />
            </Button>
          </div>
        ))}
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="xs"
            variant="outline"
            onClick={() => setRows((all) => [...all, { name: "", value: "", stored: false }])}
          >
            <Plus /> Add header
          </Button>
          {!rows.some((r) => r.name.toLowerCase() === "authorization") && (
            <Button
              type="button"
              size="xs"
              variant="outline"
              onClick={() =>
                setRows((all) => [...all, { name: "Authorization", value: "", stored: false }])
              }
            >
              <Plus /> Bearer token
            </Button>
          )}
        </div>
        <p className="text-xs text-muted-foreground">
          Token authentication: name <span className="font-mono">Authorization</span>, value{" "}
          <span className="font-mono">Bearer &lt;your token&gt;</span>.
        </p>
        {errors.headers && <p className="text-xs text-destructive">{errors.headers}</p>}
      </div>

      {test === "pending" && (
        <p role="status" className="flex items-center gap-2 text-sm">
          <Loader2 className="size-4 animate-spin" /> Connecting…
        </p>
      )}
      {typeof test === "object" && test && (
        <p role="status" className="flex items-start gap-2 text-sm break-words">
          {test.ok ? (
            <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-green-600" />
          ) : (
            <XCircle className="mt-0.5 size-4 shrink-0 text-destructive" />
          )}
          <span>
            {test.message}
            {test.server?.name && (
              <span className="text-muted-foreground">
                {" "}
                {test.server.name} {test.server.version}
              </span>
            )}
          </span>
        </p>
      )}

      {tools.length > 0 && (
        <ul className="grid gap-0.5 text-xs text-muted-foreground" aria-label="Tools of the server">
          {tools.map((tool) => (
            <li key={tool.name} className="truncate">
              <span className="font-mono text-foreground">{tool.name}</span>
              {tool.description && ` — ${tool.description}`}
            </li>
          ))}
        </ul>
      )}
      <FormError message={errors._} />
    </FormDialog>
  );
}
