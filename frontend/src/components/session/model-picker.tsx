"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  CheckIcon,
  ChevronDownIcon,
  KeyRoundIcon,
  RefreshCwIcon,
  TriangleAlertIcon,
} from "lucide-react";
import { useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { ButtonGroup } from "@/components/ui/button-group";
import { Input } from "@/components/ui/input";
import { InputGroupButton } from "@/components/ui/input-group";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  type Catalog,
  type CatalogModel,
  type SessionDetail,
  type SessionPatch,
  catalogApi,
  useCatalog,
  useUpdateSession,
} from "@/lib/agent";
import { cn } from "@/lib/utils";
import { useWorkspace } from "@/lib/workspace-store";

const PROVIDERS = [
  { id: "anthropic", label: "Claude", title: "Claude" },
  { id: "chatgpt", label: "ChatGPT", title: "ChatGPT plan" },
  { id: "openai", label: "OpenAI", title: "OpenAI API key" },
  { id: "local", label: "Compatible", title: "OpenAI-compatible server" },
];
/** A service like OpenRouter lists hundreds of models: from this many on the list has a filter. */
const FILTER_FROM = 30;
const PREFIX = /^(openai|chatgpt|local):/;
const providerOf = (modelId: string) => PREFIX.exec(modelId)?.[1] ?? "anthropic";

/** "Claude Sonnet 5.5" -> "Sonnet 5.5": the models are listed on the tab of their provider. */
const shortLabel = (label: string) => label.replace(/^Claude\s+/i, "");

const EFFORT_LABEL: Record<string, string> = { medium: "Med", xhigh: "XHigh" };
const effortLabel = (level: string) =>
  EFFORT_LABEL[level] ?? level.charAt(0).toUpperCase() + level.slice(1);

/** "1M" for the end of a model's row: its context in tokens (nothing when the provider does not say). */
function contextSize(tokens?: number | null) {
  if (!tokens) return null;
  return tokens >= 1_000_000
    ? `${Number((tokens / 1_000_000).toFixed(1))}M`
    : `${Math.round(tokens / 1000)}K`;
}

function ModelRow({
  model,
  selected,
  onSelect,
}: {
  model: CatalogModel;
  selected: boolean;
  onSelect: () => void;
}) {
  const size = contextSize(model.context_window);
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      onClick={onSelect}
      className="flex w-full items-center gap-2 rounded-md px-2 py-1 text-left outline-none hover:bg-accent focus-visible:bg-accent"
    >
      <CheckIcon className={cn("size-3.5 shrink-0", !selected && "invisible")} />
      <span className="min-w-0 flex-1 truncate" title={shortLabel(model.label)}>
        {shortLabel(model.label)}
      </span>
      {size && (
        <span
          className="shrink-0 text-xs text-muted-foreground tabular-nums"
          title={`${size} token context`}
        >
          {size}
        </span>
      )}
    </button>
  );
}

/** The models of one provider: the newest of each family, the others behind "Older models". */
function ProviderModels({
  models,
  selected,
  onPick,
}: {
  models: CatalogModel[];
  selected: CatalogModel;
  onPick: (model: CatalogModel) => void;
}) {
  const [showOlder, setShowOlder] = useState(false);
  const current = models.filter((m) => m.latest !== false);
  const older = models.filter((m) => m.latest === false);
  // A chosen older model must stay visible, so its group opens by itself.
  const chosenIsOlder = older.some((m) => m.id === selected.id);
  const olderOpen = showOlder || chosenIsOlder;

  return (
    <>
      {current.map((m) => (
        <ModelRow key={m.id} model={m} selected={m.id === selected.id} onSelect={() => onPick(m)} />
      ))}
      {older.length > 0 && (
        <button
          type="button"
          aria-expanded={olderOpen}
          disabled={chosenIsOlder}
          onClick={() => setShowOlder((v) => !v)}
          className="flex w-full items-center gap-2 rounded-md px-2 py-1 text-left text-xs text-muted-foreground outline-none hover:bg-accent focus-visible:bg-accent"
        >
          <ChevronDownIcon
            className={cn("size-3.5 transition-transform", !olderOpen && "-rotate-90")}
          />
          Older models ({older.length})
        </button>
      )}
      {olderOpen &&
        older.map((m) => (
          <ModelRow key={m.id} model={m} selected={m.id === selected.id} onSelect={() => onPick(m)} />
        ))}
    </>
  );
}

/**
 * Model and effort of one session in one popover of the prompt field. The models are those of
 * every provider set up in Settings (asked by the backend, cached for a day). Picking something stores it
 * on the session, applies from the next message, and becomes what the next new session starts with.
 */
export function ModelPicker({ session }: { session: SessionDetail }) {
  const queryClient = useQueryClient();
  const catalog = useCatalog().data;
  const updateSession = useUpdateSession(session.id);
  const [reloading, setReloading] = useState(false);
  const [filter, setFilter] = useState("");
  // The provider whose models are listed; until a tab is clicked, that of the chosen model.
  const [tab, setTab] = useState<string | null>(null);
  if (!catalog) return null;

  const modelId = session.model || catalog.default.model;
  // A model that is no longer listed (or a list that could not be loaded) still shows as chosen.
  const models: CatalogModel[] = catalog.models.some((m) => m.id === modelId)
    ? catalog.models
    : [{
          id: modelId,
          label: modelId.replace(PREFIX, ""),
          efforts: providerOf(modelId) === "local" ? [] : catalog.efforts,
        }, ...catalog.models];
  const model = models.find((m) => m.id === modelId) ?? models[0];
  const chosenEffort = session.model ? session.effort : catalog.default.effort;
  const effort = model.efforts.includes(chosenEffort) ? chosenEffort : "";

  const providers = PROVIDERS.filter(({ id }) => models.some((m) => providerOf(m.id) === id));
  const provider = providers.find(({ id }) => id === tab)?.id ?? providerOf(model.id);
  const own = models.filter((m) => providerOf(m.id) === provider);
  const showTab = (next: string | null) => {
    setTab(next);
    setFilter("");
  };

  const update = (patch: SessionPatch) =>
    updateSession.mutate(patch, {
      // The backend remembered it as the user's last choice; keep the cached catalog in step.
      onSuccess: (saved) =>
        queryClient.setQueryData<Catalog>(["agent", "catalog"], (old) =>
          old && saved.model
            ? { ...old, default: { model: saved.model, effort: saved.effort } }
            : old,
        ),
    });

  const pick = (next: CatalogModel) =>
    // Keep the chosen effort if the new model has it; otherwise the model's default.
    update({ model: next.id, effort: next.efforts.includes(effort) ? effort : "" });

  const reload = async () => {
    setReloading(true);
    try {
      queryClient.setQueryData(["agent", "catalog"], await catalogApi(true));
    } catch {
      // keep the list we have
    } finally {
      setReloading(false);
    }
  };

  return (
    <Popover onOpenChange={(open) => open && showTab(null)}>
      <PopoverTrigger
        render={
          <InputGroupButton
            size="sm"
            variant="ghost"
            aria-label={`Model: ${shortLabel(model.label)}, effort: ${effort || "model default"}`}
            disabled={updateSession.isPending}
            className="h-5 min-w-0 shrink px-1.5 text-xs"
          />
        }
      >
        {/* The chat column is narrow: the name gives way to the chosen level. */}
        <span className="truncate">
          {shortLabel(model.label)}
          {effort && <span className="text-muted-foreground"> · {effortLabel(effort)}</span>}
        </span>
        <ChevronDownIcon className="size-3" />
      </PopoverTrigger>
      <PopoverContent align="start" side="top" className="max-h-(--available-height) w-72 gap-1 overflow-y-auto p-1.5">
        {providers.length > 1 && (
          <Tabs value={provider} onValueChange={(v) => showTab(String(v))} className="shrink-0">
            <TabsList aria-label="Provider" className="w-full">
              {providers.map(({ id, label, title }) => (
                <TabsTrigger key={id} value={id} title={title} className="text-xs">
                  {label}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        )}
        {own.length >= FILTER_FROM && (
          <Input
            aria-label="Filter the models"
            placeholder="Filter…"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            className="shrink-0"
          />
        )}
        {/* The minimum keeps the tabs in place between providers with a few models each. */}
        <div role="radiogroup" aria-label="Model" className="flex min-h-36 flex-col overflow-y-auto">
          <ProviderModels
            key={provider}
            models={own.filter((m) => m.label.toLowerCase().includes(filter.trim().toLowerCase()))}
            selected={model}
            onPick={pick}
          />
        </div>
        {catalog.error && <p className="px-2 text-xs text-destructive">{catalog.error}</p>}
        {catalog.auth.configured && (
          <Button
            variant="ghost"
            size="xs"
            disabled={reloading}
            onClick={reload}
            className="justify-start text-muted-foreground"
          >
            <RefreshCwIcon className={reloading ? "animate-spin" : undefined} />
            Reload the list
          </Button>
        )}
        {model.efforts.length > 0 && (
          <>
            <div className="mt-1 border-t px-2 pt-2 text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Effort (reasoning depth)
            </div>
            <ButtonGroup role="radiogroup" aria-label="Effort" className="w-full px-1 pb-1">
              {["", ...model.efforts].map((level) => (
                <Button
                  key={level || "auto"}
                  type="button"
                  role="radio"
                  aria-checked={effort === level}
                  size="sm"
                  variant={effort === level ? "default" : "outline"}
                  className="flex-1 px-1"
                  onClick={() => update({ model: model.id, effort: level })}
                >
                  {level ? effortLabel(level) : "Auto"}
                </Button>
              ))}
            </ButtonGroup>
          </>
        )}
      </PopoverContent>
    </Popover>
  );
}

/** Why the agent cannot answer yet: no provider set up, or no model list could be read. */
export function AgentNotice() {
  const catalog = useCatalog().data;
  const openSettings = useWorkspace((s) => s.openSettings);
  if (!catalog) return null;

  if (!catalog.auth.configured) {
    return (
      <Alert>
        <KeyRoundIcon />
        <AlertTitle>No model yet</AlertTitle>
        <AlertDescription>
          <p>The agent needs an API key, your ChatGPT plan, or a server such as Ollama.</p>
          <Button size="xs" variant="outline" onClick={openSettings}>
            Add it in Settings
          </Button>
        </AlertDescription>
      </Alert>
    );
  }
  // One provider that is down is told in the picker; here only when nothing is left to pick.
  if (catalog.error && catalog.models.length === 0) {
    return (
      <Alert>
        <TriangleAlertIcon />
        <AlertDescription>{catalog.error}</AlertDescription>
      </Alert>
    );
  }
  return null;
}
