import { cn } from "cn";

/** The mark: two cursors in one shell, the operator's and the agent's. Same as `app/icon.svg`. */
export function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden className={cn("size-6 shrink-0", className)}>
      <rect x="4" y="4" width="6.5" height="16" rx="1.5" className="fill-you" />
      <rect x="13.5" y="4" width="6.5" height="16" rx="1.5" className="fill-agent" />
    </svg>
  );
}
