"use client";

import { CircleArrowUp } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverDescription,
  PopoverHeader,
  PopoverTitle,
  PopoverTrigger,
} from "@/components/ui/popover";
import { Spinner } from "@/components/ui/spinner";
import { errorText } from "@/lib/agent-files";
import { useStartUpdate, useUpdate } from "@/lib/update";

/**
 * A newer release, in the top bar only while there is one: what the update interrupts, and the
 * button that starts it. The page reloads itself once the new version answers.
 */
export function UpdateButton() {
  const update = useUpdate().data;
  const start = useStartUpdate();
  const [open, setOpen] = useState(false);
  const updatingFrom = useRef<string | null>(null);

  useEffect(() => {
    if (!update) return;
    if (updatingFrom.current !== null && updatingFrom.current !== update.version) {
      window.location.reload();
    } else if (update.state === "running") {
      updatingFrom.current = update.version;
    }
  }, [update]);

  if (!update || (!update.available && update.state !== "running")) return null;
  const running = update.state === "running";
  const failed = update.state === "failed";
  const agents = update.running_agents;

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (next) start.reset();
      }}
    >
      <PopoverTrigger render={<Button size="xs" variant={failed ? "destructive" : "secondary"} />}>
        {running ? <Spinner /> : <CircleArrowUp />}
        {running ? "Updating…" : failed ? "Update failed" : `Update to ${update.available}`}
      </PopoverTrigger>
      <PopoverContent align="end" className="w-96">
        <PopoverHeader>
          <PopoverTitle>
            {running ? "Updating ShellPair" : `ShellPair ${update.available} is available`}
          </PopoverTitle>
          <PopoverDescription>
            Takes 2–5 minutes and restarts services. Please avoid using ShellPair until it is
            complete.
          </PopoverDescription>
        </PopoverHeader>
        {!running && agents > 0 && (
          <p className="text-destructive">
            {agents === 1 ? "An agent is working now" : `${agents} agents are working now`} and will
            be interrupted.
          </p>
        )}
        {failed && (
          <>
            <p className="text-destructive">The last update failed. The end of its log:</p>
            <pre className="max-h-48 overflow-auto rounded-md bg-muted px-2 py-1.5 font-mono text-xs whitespace-pre-wrap">
              {update.log || "The log is empty."}
            </pre>
          </>
        )}
        {!running && !update.can_update && (
          <p>
            Run <code>./upgrade.sh</code> on the server to update.
          </p>
        )}
        {start.isError && (
          <p role="alert" className="text-destructive">
            {errorText(start.error)}
          </p>
        )}
        {!running && (
          <div className="flex items-center justify-between gap-2">
            <a href={update.release_url} target="_blank" rel="noreferrer" className="underline">
              What is new
            </a>
            {update.can_update && (
              <Button
                size="sm"
                disabled={start.isPending}
                onClick={() => start.mutate(undefined, { onSuccess: () => setOpen(false) })}
              >
                {failed ? "Try again" : "Update"}
              </Button>
            )}
          </div>
        )}
      </PopoverContent>
    </Popover>
  );
}
