import { ClipboardCheck } from "lucide-react";

import { cn } from "cn";

/**
 * The "Copied to clipboard" notice: it pops in fast (100 ms, in the class), stays until this
 * long after the copy, and fades out slower (250 ms).
 */
export const COPIED_SHOWN_MS = 500;

/**
 * `navigator.clipboard` exists only on https and localhost; ShellPair is also opened over plain
 * http at its VPN address, where the old `execCommand` still works.
 */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard) {
      await navigator.clipboard.writeText(text);
      return true;
    }
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    const done = document.execCommand("copy");
    area.remove();
    return done;
  } catch {
    return false;
  }
}

/**
 * Shown in the middle of a `relative` parent after a selection was copied (terminals). Always in the tree, so that it fades both in and out.
 */
export function CopiedNotice({ shown }: { shown: boolean }) {
  return (
    <div
      role="status"
      aria-label={shown ? "Copied to clipboard" : undefined}
      className={cn(
        "pointer-events-none absolute top-1/2 left-1/2 z-20 flex size-14 -translate-1/2 items-center justify-center rounded-xl bg-secondary/90 text-secondary-foreground shadow-md transition-[opacity,scale]",
        shown ? "scale-100 opacity-100 duration-100 ease-out" : "scale-90 opacity-0 duration-250 ease-in",
      )}
    >
      <ClipboardCheck className="size-7" strokeWidth={1} />
    </div>
  );
}
