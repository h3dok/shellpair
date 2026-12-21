"use client";

import { isToolUIPart, type UIMessage } from "ai";
import { CircleCheckIcon, CircleDashedIcon, CircleIcon, FlagIcon, MinusIcon } from "lucide-react";
import { useEffect, useState } from "react";

import { toolName } from "@/components/chat/tool-call";
import type { PlanStepView } from "@/components/chat/tool-views";
import { Spinner } from "@/components/ui/spinner";
import { cn } from "@/lib/utils";

/** How long a plan stays on screen after its last step was marked. */
const LINGER_MS = 5000;
/** The time it takes to fold away (the `duration-300` below). */
const LEAVE_MS = 300;

/**
 * The plan as the live conversation has it: the answer of the last `update_plan` /
 * `plan_checkpoint` call. The saved plan covers a conversation that was just opened.
 */
export function currentPlan(messages: UIMessage[], saved: PlanStepView[]): PlanStepView[] {
  for (let m = messages.length - 1; m >= 0; m--) {
    const parts = messages[m].parts;
    for (let p = parts.length - 1; p >= 0; p--) {
      const part = parts[p];
      if (!isToolUIPart(part) || part.state !== "output-available") continue;
      const name = toolName(part);
      if (name !== "update_plan" && name !== "plan_checkpoint") continue;
      const plan = (part.output as { plan?: PlanStepView[] } | undefined)?.plan;
      if (Array.isArray(plan)) return plan;
    }
  }
  return saved;
}

/** One colour for every state: the shape says which. */
function StepIcon({ step, running }: { step: PlanStepView; running: boolean }) {
  // A filled disc with the check cut out of it: the disc (fill and outline, so it is as large as
  // the other icons) is the colour, the check is drawn in the background's.
  if (step.status === "done")
    return (
      <CircleCheckIcon className="size-3.5 text-background [&_circle]:fill-muted-foreground [&_circle]:stroke-muted-foreground" />
    );
  if (step.status === "skipped") return <MinusIcon className="size-3.5 text-muted-foreground" />;
  if (step.status === "in_progress")
    return running ? <Spinner className="size-3.5 stroke-[1.5] opacity-70" /> : <CircleIcon className="size-3.5" />;
  return <CircleDashedIcon className="size-3.5 text-muted-foreground" />;
}

/**
 * The agent's plan above the composer: the list of its steps, a little narrower than the composer
 * and on the page's own background. A plan belongs to a task: when every step is done or skipped
 * it stays for a moment, so the last mark is seen, and goes away (the conversation keeps where it
 * stood, on the "Updated the plan" rows). One that was finished before the tab was opened is not
 * shown at all.
 */
export function PlanStrip({
  plan,
  running,
}: {
  plan: PlanStepView[];
  /** Whether the agent is working now (spins the current step). */
  running: boolean;
}) {
  const closed = plan.every((s) => s.status === "done" || s.status === "skipped");
  // "shown" while the plan is open; after it closed it lingers, folds away ("leaving") and is gone.
  const [phase, setPhase] = useState<"hidden" | "shown" | "leaving">("hidden");
  if (!closed && phase !== "shown") setPhase("shown");
  useEffect(() => {
    if (!closed || phase === "hidden") return;
    const timer = setTimeout(
      () => setPhase(phase === "shown" ? "leaving" : "hidden"),
      phase === "shown" ? LINGER_MS : LEAVE_MS,
    );
    return () => clearTimeout(timer);
  }, [closed, phase]);

  if (plan.length === 0 || phase === "hidden") return null;
  return (
    // Unfolds when it appears (`starting:`) and folds when it leaves: the height goes through the
    // grid row, so the composer below moves smoothly instead of jumping.
    <div
      className={cn(
        "mx-10 grid transition-[grid-template-rows,opacity] duration-300 ease-out starting:grid-rows-[0fr] starting:opacity-0",
        phase === "leaving" ? "grid-rows-[0fr] opacity-0" : "grid-rows-[1fr] opacity-100",
      )}
    >
      <div className="min-h-0 overflow-hidden">
        <ol className="grid max-h-48 gap-1.5 overflow-y-auto rounded-lg border px-3 py-2 text-xs">
          {plan.map((step) => (
            <li key={step.id} className="flex items-start gap-2">
              <span className="mt-px shrink-0">
                <StepIcon step={step} running={running} />
              </span>
              <span
                className={cn(
                  "min-w-0",
                  step.status !== "in_progress" && "text-muted-foreground",
                  step.status === "skipped" && "line-through",
                )}
              >
                {step.text}
                {step.checkpoint && (
                  <span className="ml-1.5 inline-flex items-center gap-0.5 text-muted-foreground">
                    <FlagIcon className="size-3" />
                    {step.checkpoint_approved ? "approved" : "needs your approval"}
                  </span>
                )}
              </span>
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}
