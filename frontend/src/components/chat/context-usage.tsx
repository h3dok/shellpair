"use client";

import { InputGroupButton } from "@/components/ui/input-group";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Progress } from "@/components/ui/progress";
import { type SessionDetail, useCatalog } from "@/lib/agent";

const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
const formatTokens = (tokens: number) => compact.format(tokens);

/**
 * How much of the model's context window the conversation takes, with the session's token
 * totals: a hover previews them, a click keeps them open until the next click elsewhere. Nothing is shown before the first answer.
 */
export function ContextUsage({ session }: { session: SessionDetail }) {
  const catalog = useCatalog().data;
  const usage = session.usage;
  const used = usage?.context_tokens ?? 0;
  if (!used) return null;

  const modelId = session.model || catalog?.default.model;
  const limit = catalog?.models.find((m) => m.id === modelId)?.context_window ?? null;
  const percent = limit ? Math.min(100, Math.round((used / limit) * 100)) : null;
  const cached = usage?.cache_read_tokens ?? 0;
  const rows = [
    { label: "Input", value: usage?.input_tokens ?? 0 },
    { label: "of it read from cache", value: cached },
    { label: "Output", value: usage?.output_tokens ?? 0 },
  ];

  return (
    <Popover>
      <PopoverTrigger
        openOnHover
        delay={10}
        closeDelay={100}
        render={
          <InputGroupButton
            size="sm"
            variant="ghost"
            className="h-5 px-1.5 text-xs tabular-nums"
            aria-label={
              percent === null
                ? `Context: ${formatTokens(used)} tokens`
                : `Context: ${percent}% used`
            }
          />
        }
      >
        {percent === null ? formatTokens(used) : `${percent}%`}
      </PopoverTrigger>
      <PopoverContent side="top" align="end" className="w-64 gap-3 p-2.5">
        <div className="flex items-center justify-between gap-3 text-sm">
          <span className="font-medium">Context</span>
          <span className="text-muted-foreground tabular-nums">
            {formatTokens(used)}
            {limit ? ` / ${formatTokens(limit)}` : " tokens"}
          </span>
        </div>
        {percent !== null && <Progress value={percent} aria-label="Context used" />}
        <div className="flex flex-col gap-1 text-sm">
          <span className="text-xs text-muted-foreground">
            This session, {usage?.requests ?? 0} model requests
          </span>
          {rows.map((row) => (
            <div key={row.label} className="flex justify-between gap-3">
              <span className="text-muted-foreground">{row.label}</span>
              <span className="tabular-nums">{formatTokens(row.value)}</span>
            </div>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  );
}
