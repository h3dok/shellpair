"use client";

import { CircleArrowUp, RefreshCw } from "lucide-react";
import { useState } from "react";

import { cn } from "cn";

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
import { useCheckUpdate, useStartUpdate, useUpdate } from "@/lib/update";

/**
 * Beside the user's name: an icon that checks for a newer release, or, while there is one, the
 * button that says so, with what the update interrupts and its start. Not in the dev stack, which
 * has no version.
 */
export function UpdateButton() {
  const update = useUpdate().data;
  const start = useStartUpdate();
  const check = useCheckUpdate();
  const [open, setOpen] = useState(false);

  if (!update?.version) return null;
  const running = update.state === "running";
  const offered = running || update.available !== "";
  const failed = update.state === "failed";
  const agents = update.running_agents;

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) return;
        start.reset();
        if (!offered) check.mutate();
      }}
    >
      {offered ? (
        <PopoverTrigger
          render={
            <Button
              size="xs"
              variant={failed ? "destructive" : "ghost"}
              title={failed || running ? undefined : `Update to ${update.available}`}
              // Amber: something for the operator to do. No fill: the name beside it has none either.
              className={cn(!failed && "text-you hover:text-you aria-expanded:text-you")}
            />
          }
        >
          {running ? <Spinner /> : <CircleArrowUp />}
          {running ? "Updating…" : failed ? "Update failed" : "Update"}
        </PopoverTrigger>
      ) : (
        <PopoverTrigger
          render={
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="Check for updates"
              title="Check for updates"
            />
          }
        >
          {check.isPending ? <Spinner /> : <RefreshCw />}
        </PopoverTrigger>
      )}
      {offered ? (
        <PopoverContent side="top" align="start" className="w-96">
          <PopoverHeader>
            <PopoverTitle>
              {running ? "Updating ShellPair" : `ShellPair ${update.available} is available`}
            </PopoverTitle>
            <PopoverDescription>
              Takes a few minutes and restarts services. Please avoid using ShellPair until it is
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
      ) : (
        <PopoverContent side="top" align="start">
          <PopoverHeader>
            <PopoverTitle>ShellPair {update.version}</PopoverTitle>
            <PopoverDescription role="status">
              {check.isPending
                ? "Checking for updates…"
                : check.isError
                  ? errorText(check.error)
                  : "This is the newest version."}
            </PopoverDescription>
          </PopoverHeader>
        </PopoverContent>
      )}
    </Popover>
  );
}
