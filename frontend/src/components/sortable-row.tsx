"use client";

import { combine } from "@atlaskit/pragmatic-drag-and-drop/combine";
import {
  draggable,
  dropTargetForElements,
} from "@atlaskit/pragmatic-drag-and-drop/element/adapter";
import { setCustomNativeDragPreview } from "@atlaskit/pragmatic-drag-and-drop/element/set-custom-native-drag-preview";
import { cn } from "cn";
import { GripVertical, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";

/** `list` with the item at `from` put at `to`. */
export function moveItem<T>(list: T[], from: number, to: number): T[] {
  const next = [...list];
  next.splice(to, 0, ...next.splice(from, 1));
  return next;
}

/**
 * A row of a list edited in a dialog (bookmarks, a host's web links): a grip, the row's fields
 * (`children`) and a button that removes it. Dragged by the grip onto another row, it takes that
 * row's place (`onMove`, see `moveItem`).
 */
export function SortableRow({
  index,
  onMove,
  onRemove,
  children,
}: {
  index: number;
  onMove: (from: number, to: number) => void;
  onRemove: () => void;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const grip = useRef<HTMLSpanElement>(null);
  // Where the dragged row will land: below this one when it comes from above, else above it.
  const [over, setOver] = useState<"above" | "below" | null>(null);
  const [dragging, setDragging] = useState(false);
  useEffect(() => {
    const from = (data: Record<string, unknown>) => data.sortableRow as number;
    return combine(
      draggable({
        element: ref.current!,
        dragHandle: grip.current!,
        getInitialData: () => ({ sortableRow: index }),
        // The browser's own picture of a row inside a dialog takes in the dialog above the row,
        // so the picture is a copy of the row, drawn outside the dialog.
        onGenerateDragPreview: ({ nativeSetDragImage }) =>
          setCustomNativeDragPreview({
            nativeSetDragImage,
            render: ({ container }) => {
              const row = ref.current!;
              const copy = row.cloneNode(true) as HTMLElement;
              copy.style.width = `${row.offsetWidth}px`;
              copy.classList.add("rounded-lg", "bg-popover");
              container.appendChild(copy);
            },
          }),
        onDragStart: () => setDragging(true),
        onDrop: () => setDragging(false),
      }),
      dropTargetForElements({
        element: ref.current!,
        canDrop: ({ source }) =>
          typeof source.data.sortableRow === "number" && from(source.data) !== index,
        onDragEnter: ({ source }) => setOver(from(source.data) < index ? "below" : "above"),
        onDragLeave: () => setOver(null),
        onDrop: ({ source }) => {
          setOver(null);
          onMove(from(source.data), index);
        },
      }),
    );
  }, [index, onMove]);

  return (
    <div
      ref={ref}
      className={cn(
        "flex gap-2 border-y-2 border-transparent",
        over === "above" && "border-t-primary",
        over === "below" && "border-b-primary",
        dragging && "opacity-40",
      )}
    >
      <span
        ref={grip}
        title="Drag to reorder"
        className="flex cursor-grab items-center text-muted-foreground"
      >
        <GripVertical className="size-4" />
      </span>
      {children}
      <Button
        type="button"
        size="icon"
        variant="ghost"
        aria-label="Remove"
        title="Remove"
        onClick={onRemove}
      >
        <X />
      </Button>
    </div>
  );
}
