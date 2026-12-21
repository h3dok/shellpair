"use client";

import {
  ActivityIcon,
  type LucideIcon,
  NetworkIcon,
  RouterIcon,
  ScrollTextIcon,
  ServerCogIcon,
  ShieldCheckIcon,
} from "lucide-react";

import { Button } from "@/components/ui/button";

type Group = { id: string; label: string; icon: LucideIcon; prompts: string[] };

/**
 * One-click prompts for an empty conversation. A click sends the prompt at once, so every one
 * of them only looks at the host: nothing here installs, restarts or changes anything.
 */
const GROUPS: Group[] = [
  {
    id: "health",
    label: "Health",
    icon: ActivityIcon,
    prompts: [
      "Check disk, memory and load",
      "What is using the most CPU and memory?",
      "Find what is filling up the disk",
      "OS version, kernel and uptime",
    ],
  },
  {
    id: "services",
    label: "Services",
    icon: ServerCogIcon,
    prompts: [
      "Show failed systemd services",
      "List Docker containers and their state",
      "List pending package updates",
      "Inventory this host and save it to the notes",
    ],
  },
  {
    id: "logs",
    label: "Logs",
    icon: ScrollTextIcon,
    prompts: [
      "Summarise recent errors in the logs",
      "What happened since the last boot?",
      "Show OOM kills and kernel errors",
      "Summarise today's web server errors",
    ],
  },
  {
    id: "network",
    label: "Network",
    icon: NetworkIcon,
    prompts: [
      "Show interfaces, addresses and routes",
      "List open ports and what listens on them",
      "Check DNS and internet connectivity",
      "Show the firewall rules",
    ],
  },
  {
    id: "security",
    label: "Security",
    icon: ShieldCheckIcon,
    prompts: [
      "Show failed SSH logins of the last day",
      "List users with a shell or sudo rights",
      "Review the SSH server configuration",
      "Find TLS certificates expiring soon",
    ],
  },
  {
    id: "devices",
    label: "Devices",
    icon: RouterIcon,
    prompts: [
      "Show interface status and errors",
      "Show active alarms and hardware health",
      "Show BGP and OSPF neighbours",
      "What changed in the configuration lately?",
    ],
  },
];

type Props = { disabled?: boolean; onPick: (prompt: string) => void };

export function Suggestions({ disabled, onPick }: Props) {
  return (
    <div className="flex w-full flex-col gap-4">
      {GROUPS.map(({ id, label, icon: Icon, prompts }) => (
        <section key={id} className="flex flex-col items-center gap-2">
          <h3 className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <Icon className="size-3.5" />
            {label}
          </h3>
          <div className="flex flex-wrap justify-center gap-1.5">
            {prompts.map((prompt) => (
              <Button
                key={prompt}
                variant="outline"
                size="sm"
                className="h-auto min-h-7 max-w-full whitespace-normal"
                disabled={disabled}
                onClick={() => onPick(prompt)}
              >
                {prompt}
              </Button>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}
