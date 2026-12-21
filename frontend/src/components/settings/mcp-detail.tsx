"use client";

import { ArrowLeft, CheckCircle2, Loader2, Pencil, RefreshCw, Trash2 } from "lucide-react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { describeError, type McpServer, useMcpTools, useSaveMcpServer } from "@/lib/mcp";

/** One MCP server: its state, the tools it offers right now, and which of them the agent gets. */
export function McpDetail({
  server,
  onBack,
  onEdit,
  onDelete,
}: {
  server: McpServer;
  onBack: () => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const tools = useMcpTools(server.id);
  const save = useSaveMcpServer();
  const result = tools.data;
  const offered = result?.ok ? result.tools : [];
  const off = new Set(server.disabled_tools);
  const on = offered.filter((t) => !off.has(t.name)).length;

  const setDisabled = (disabled: string[]) =>
    save.mutate({
      id: server.id,
      name: server.name,
      url: server.url,
      enabled: server.enabled,
      disabled_tools: [...new Set(disabled)].sort(),
    });
  const toggle = (name: string, enabled: boolean) =>
    setDisabled(enabled ? server.disabled_tools.filter((n) => n !== name) : [...server.disabled_tools, name]);
  // Names the server no longer offers stay in the list of switched-off tools untouched.
  const gone = server.disabled_tools.filter((n) => !offered.some((t) => t.name === n));
  const setAll = (enabled: boolean) => setDisabled(enabled ? gone : [...gone, ...offered.map((t) => t.name)]);

  return (
    <section className="grid gap-4" aria-labelledby="mcp-detail-title">
      <div>
        <Button size="xs" variant="ghost" onClick={onBack} className="-ml-2">
          <ArrowLeft /> MCP servers
        </Button>
      </div>

      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <h2 id="mcp-detail-title" className="flex items-center gap-2 font-medium">
            {server.name}
            {!server.enabled && <Badge variant="outline">off</Badge>}
          </h2>
          <p className="truncate font-mono text-xs text-muted-foreground">{server.url}</p>
        </div>
        <label className="flex items-center gap-2 text-sm">
          Enabled
          <Switch
            size="sm"
            checked={server.enabled}
            disabled={save.isPending}
            onCheckedChange={(enabled) =>
              save.mutate({ id: server.id, name: server.name, url: server.url, enabled })
            }
          />
        </label>
        <Button size="sm" variant="outline" onClick={onEdit}>
          <Pencil /> Edit
        </Button>
        <Button size="sm" variant="outline" onClick={onDelete}>
          <Trash2 /> Delete
        </Button>
      </div>

      <dl className="grid gap-1 text-sm">
        <div className="flex gap-2">
          <dt className="w-24 shrink-0 text-muted-foreground">Description</dt>
          <dd className="min-w-0 break-words">
            {server.description || (
              <span className="text-muted-foreground">
                not set: the agent sees only the tool names (Edit to add one)
              </span>
            )}
          </dd>
        </div>
        <div className="flex gap-2">
          <dt className="w-24 shrink-0 text-muted-foreground">Headers</dt>
          <dd className="min-w-0 break-words">
            {server.headers.length === 0 ? (
              <span className="text-muted-foreground">none</span>
            ) : (
              server.headers.map((h) => (
                <Badge key={h.name} variant="secondary" className="mr-1 font-mono">
                  {h.name}
                </Badge>
              ))
            )}
          </dd>
        </div>
        <div className="flex gap-2">
          <dt className="w-24 shrink-0 text-muted-foreground">Agent sees</dt>
          <dd className="font-mono text-xs break-all">mcp_{server.name}_&lt;tool&gt;</dd>
        </div>
      </dl>

      <div className="flex items-center gap-2">
        <h3 className="flex-1 text-sm font-medium">
          Tools{result?.ok && ` · ${on} of ${offered.length} turned on`}
        </h3>
        {offered.length > 0 && (
          <>
            <Button size="xs" variant="outline" disabled={save.isPending || on === offered.length} onClick={() => setAll(true)}>
              Turn all on
            </Button>
            <Button size="xs" variant="outline" disabled={save.isPending || on === 0} onClick={() => setAll(false)}>
              Turn all off
            </Button>
          </>
        )}
        <Button size="xs" variant="outline" disabled={tools.isFetching} onClick={() => tools.refetch()}>
          {tools.isFetching ? <Loader2 className="animate-spin" /> : <RefreshCw />} Refresh
        </Button>
      </div>

      {tools.isPending && (
        <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" /> Connecting…
        </p>
      )}
      {tools.isError && (
        <Alert variant="destructive">
          <AlertTitle>Could not ask the server</AlertTitle>
          <AlertDescription>{describeError(tools.error)}</AlertDescription>
        </Alert>
      )}
      {result && !result.ok && (
        <Alert variant="destructive">
          <AlertTitle>The server did not connect</AlertTitle>
          <AlertDescription className="break-words">{result.message}</AlertDescription>
        </Alert>
      )}
      {save.isError && (
        <Alert variant="destructive">
          <AlertTitle>Could not save</AlertTitle>
          <AlertDescription>{describeError(save.error)}</AlertDescription>
        </Alert>
      )}
      {result?.ok && (
        <>
          <p role="status" className="flex items-center gap-2 text-xs text-muted-foreground">
            <CheckCircle2 className="size-4 text-green-600" />
            Connected
            {result.server?.name && ` to ${result.server.name} ${result.server.version ?? ""}`}
          </p>
          {offered.length === 0 ? (
            <p className="text-sm text-muted-foreground">The server offers no tools.</p>
          ) : (
            <ul className="divide-y rounded-lg border" aria-label="Tools of the server">
              {offered.map((tool) => (
                <li key={tool.name} className="flex items-start gap-3 p-3">
                  <div className="min-w-0 flex-1">
                    <span className="font-mono text-[0.8125rem] break-all">{tool.name}</span>
                    {tool.description && (
                      <p className="text-xs break-words text-muted-foreground">{tool.description}</p>
                    )}
                  </div>
                  <Switch
                    size="sm"
                    className="mt-0.5 shrink-0"
                    checked={!off.has(tool.name)}
                    disabled={save.isPending}
                    aria-label={`${off.has(tool.name) ? "Turn on" : "Turn off"} ${tool.name} for the agent`}
                    onCheckedChange={(enabled) => toggle(tool.name, enabled)}
                  />
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}
