import { cn } from "cn";

/**
 * Classes of a drag handle that sits on a panel edge: the hit area is 8px wide, but what shows on
 * hover / focus / drag is a thin line in its middle. Put it on an element that is `absolute`
 * (the caller positions it) and pass `active` while a drag is going.
 */
export function resizeHandle(orientation: "vertical" | "horizontal", active = false) {
  const vertical = orientation === "vertical";
  return cn(
    "touch-none outline-none",
    "after:pointer-events-none after:absolute after:bg-transparent after:transition-colors",
    vertical
      ? "w-2 cursor-col-resize after:inset-y-0 after:left-1/2 after:w-px after:-translate-x-1/2"
      : "h-2 cursor-row-resize after:inset-x-0 after:top-1/2 after:h-px after:-translate-y-1/2",
    "hover:after:bg-primary/50 focus-visible:after:bg-primary/60",
    active && "after:bg-primary/60",
  );
}
