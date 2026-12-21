"use client";

import { Button } from "@/components/ui/button";

/**
 * One-click prompts for an empty conversation. A click sends the prompt at once, so every one
 * of them only looks at the host: nothing here installs, restarts or changes anything.
 * `prompt` is what is sent when it is not the label itself: here a built-in runbook.
 */
const PROMPTS: { label: string; prompt?: string }[] = [
  { label: "Full security and health review", prompt: "/audit-host" },
  { label: "Check disk, memory and load" },
  { label: "Show failed systemd services" },
  { label: "Summarise recent errors in the logs" },
  { label: "List open ports and what listens on them" },
  { label: "List pending package updates" },
  { label: "Inventory this host and save it to the notes" },
];

type Props = { disabled?: boolean; onPick: (prompt: string) => void };

export function Suggestions({ disabled, onPick }: Props) {
  return (
    <div className="flex flex-wrap justify-center gap-1.5">
      {PROMPTS.map(({ label, prompt = label }) => (
        <Button
          key={label}
          variant="outline"
          size="sm"
          className="h-auto min-h-7 max-w-full whitespace-normal"
          disabled={disabled}
          onClick={() => onPick(prompt)}
        >
          {label}
        </Button>
      ))}
    </div>
  );
}
