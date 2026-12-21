"use client";

import { PlugIcon } from "lucide-react";
import { type KeyboardEvent, useState } from "react";

import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { type Runbook, type RunbookGroup, useRunbooks } from "@/lib/runbooks";
import { useWorkspace } from "@/lib/workspace-store";

/** The command being typed: a `/` at the very start and no space after it yet. */
const TYPING = /^\/([a-z0-9-]*)$/i;

const matches = (group: RunbookGroup, runbook: Runbook, q: string) =>
  [runbook.name, runbook.title, runbook.description, group.label].some((text) =>
    text.toLowerCase().includes(q),
  );

/**
 * The runbook menu of the message field: what it shows for the text typed so far, and the keys
 * it takes while it is open (the field keeps the focus, so they come from the field).
 */
export function useRunbookMenu(value: string, onChange: (value: string) => void) {
  const typed = TYPING.exec(value);
  // Esc closes the menu for the text as it is; typing on opens it again.
  const [closedFor, setClosedFor] = useState<string | null>(null);
  const open = typed !== null && closedFor !== value;
  const { data } = useRunbooks(open);
  const openSettings = useWorkspace((s) => s.openSettings);
  const [chosen, setChosen] = useState("");

  const q = (typed?.[1] ?? "").toLowerCase();
  const groups = (data?.groups ?? [])
    .map((group) => ({ ...group, runbooks: group.runbooks.filter((r) => matches(group, r, q)) }))
    .filter((group) => group.runbooks.length > 0);
  const flat = groups.flatMap((group) => group.runbooks.map((runbook) => ({ group, runbook })));
  const active = flat.some((f) => f.runbook.name === chosen) ? chosen : (flat[0]?.runbook.name ?? "");

  /** A runbook of a server that is not connected leads to the settings instead. */
  const pick = (name: string) => {
    const found = flat.find((f) => f.runbook.name === name);
    if (!found) return;
    if (found.group.connected) onChange(`/${name} `);
    else openSettings();
  };

  /** True when the key was the menu's. */
  const onKeyDown = (e: KeyboardEvent) => {
    if (!open || e.nativeEvent.isComposing) return false;
    if (e.key === "Escape") {
      setClosedFor(value);
      return true;
    }
    if (flat.length === 0) return false;
    const at = flat.findIndex((f) => f.runbook.name === active);
    if (e.key === "ArrowDown") setChosen(flat[(at + 1) % flat.length].runbook.name);
    else if (e.key === "ArrowUp") setChosen(flat[(at - 1 + flat.length) % flat.length].runbook.name);
    else if ((e.key === "Enter" && !e.shiftKey) || e.key === "Tab") pick(active);
    else return false;
    return true;
  };

  return { open, groups, active, setActive: setChosen, pick, onKeyDown, loaded: data !== undefined };
}

/** The list itself, drawn above the message field. */
export function RunbookMenu({
  groups,
  active,
  setActive,
  pick,
  loaded,
}: Omit<ReturnType<typeof useRunbookMenu>, "open" | "onKeyDown">) {
  return (
    <Command
      shouldFilter={false}
      value={active}
      onValueChange={setActive}
      className="absolute right-0 bottom-full left-0 z-50 mb-1 h-auto rounded-lg! border shadow-md"
      // A click must not take the focus from the field.
      onMouseDown={(e) => e.preventDefault()}
    >
      <CommandList className="max-h-72">
        {loaded && <CommandEmpty className="py-2 text-xs">No runbook with that name.</CommandEmpty>}
        {groups.map((group) => (
          <CommandGroup
            key={`${group.label}:${group.mcp}`}
            heading={
              <span className="flex items-center gap-1.5">
                {group.label}
                {!group.connected && (
                  <span className="ml-auto flex items-center gap-1 font-normal [&_svg]:size-3">
                    <PlugIcon /> not connected
                  </span>
                )}
              </span>
            }
          >
            {group.runbooks.map((runbook) => (
              <CommandItem
                key={runbook.name}
                value={runbook.name}
                onSelect={() => pick(runbook.name)}
                title={
                  group.connected
                    ? runbook.description
                    : `Needs the MCP server "${group.mcp}": add it in Settings → MCP servers`
                }
                className={group.connected ? undefined : "text-muted-foreground"}
              >
                <span className="shrink-0 font-mono text-xs">/{runbook.name}</span>
                <span className="truncate text-xs text-muted-foreground">{runbook.description}</span>
              </CommandItem>
            ))}
          </CommandGroup>
        ))}
      </CommandList>
    </Command>
  );
}
