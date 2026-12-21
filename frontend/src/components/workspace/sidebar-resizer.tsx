"use client";

import { useRef } from "react";

import { useSidebar } from "@/components/ui/sidebar";
import { resizeHandle } from "@/lib/resize-handle";
import { useWorkspace } from "@/lib/workspace-store";
import { cn } from "cn";

export const SIDEBAR_DEFAULT = 256;
const MIN = 180;
const MAX = 560;
/** Dragged narrower than this, the sidebar is hidden instead. */
const HIDE_BELOW = 120;

/**
 * Drag handle on the sidebar's right edge. The width is written to the provider's
 * `--sidebar-width` while dragging (no re-render per move) and stored when the drag ends;
 * dragging past the minimum hides the sidebar, double click restores the default width.
 */
export function SidebarResizer() {
  const { setOpen } = useSidebar();
  const setSidebarWidth = useWorkspace((s) => s.setSidebarWidth);
  const wrapper = useRef<HTMLElement | null>(null);
  const width = useRef<number | null>(null);

  const apply = (px: number) => {
    wrapper.current?.style.setProperty("--sidebar-width", `${px}px`);
  };
  const clamp = (px: number) => Math.round(Math.max(MIN, Math.min(px, MAX)));

  const finish = () => {
    const el = wrapper.current;
    if (!el) return;
    delete el.dataset.resizing;
    wrapper.current = null;
    const px = width.current;
    width.current = null;
    if (px === null) return;
    if (px < HIDE_BELOW) {
      setOpen(false);
      apply(useWorkspace.getState().sidebarWidth ?? SIDEBAR_DEFAULT); // reopens as it was
    } else {
      setSidebarWidth(clamp(px));
    }
  };

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize the sidebar"
      title="Drag to resize, double click to reset"
      tabIndex={0}
      className={cn(
        "absolute inset-y-0 -right-1 z-30 data-[active=true]:after:bg-primary/60",
        resizeHandle("vertical"),
      )}
      onPointerDown={(e) => {
        const el = e.currentTarget.closest<HTMLElement>("[data-slot=sidebar-wrapper]");
        if (!el) return;
        e.currentTarget.setPointerCapture(e.pointerId);
        wrapper.current = el;
        el.dataset.resizing = "true";
        e.currentTarget.dataset.active = "true";
      }}
      onPointerMove={(e) => {
        if (!wrapper.current) return;
        const left = wrapper.current.getBoundingClientRect().left;
        const raw = e.clientX - left;
        width.current = raw;
        apply(raw < HIDE_BELOW ? MIN : clamp(raw));
      }}
      onPointerUp={(e) => {
        delete e.currentTarget.dataset.active;
        finish();
      }}
      onPointerCancel={(e) => {
        delete e.currentTarget.dataset.active;
        width.current = null;
        finish();
      }}
      onDoubleClick={() => setSidebarWidth(null)}
      onKeyDown={(e) => {
        if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
        e.preventDefault();
        const now = useWorkspace.getState().sidebarWidth ?? SIDEBAR_DEFAULT;
        setSidebarWidth(clamp(now + (e.key === "ArrowRight" ? 24 : -24)));
      }}
    />
  );
}
