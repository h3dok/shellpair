"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MoreHorizontal, Plus } from "lucide-react";
import { useCallback, useState } from "react";

import { FormDialog, FormError } from "@/components/inventory/dialogs";
import { SortableRow, moveItem } from "@/components/sortable-row";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api";

type Bookmark = { name: string; url: string };

const URL = "/inventory/bookmarks/";
const KEY = ["bookmarks"];

/**
 * Bookmarks, as in a browser: names of sites above the tab bar, a click opens one in a new
 * browser tab. The left part of the top bar (`TopBar`). The "…" after the last one opens the dialog that edits the list. The backend keeps the list as a whole
 * (`/api/inventory/bookmarks/`).
 */
export function BookmarksBar() {
  const bookmarks = useQuery({ queryKey: KEY, queryFn: () => api<Bookmark[]>(URL) }).data;
  const [editing, setEditing] = useState(false);
  return (
    <nav
      aria-label="Bookmarks"
      className="flex min-w-0 flex-1 items-center gap-3 px-3 text-xs text-muted-foreground"
    >
      {/* Not there while empty: the gap after it would push the button away from the edge. */}
      {!!bookmarks?.length && (
      <div className="flex min-w-0 items-center gap-3 overflow-hidden">
        {bookmarks.map((b, i) => (
          <a
            key={i}
            href={b.url}
            target="_blank"
            rel="noopener noreferrer"
            title={b.url}
            className="shrink-0 hover:text-foreground"
          >
            {b.name}
          </a>
        ))}
      </div>
      )}
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label="Edit bookmarks"
        title="Edit bookmarks"
        onClick={() => setEditing(true)}
      >
        <MoreHorizontal />
      </Button>
      {editing && bookmarks && (
        <BookmarksDialog bookmarks={bookmarks} onClose={() => setEditing(false)} />
      )}
    </nav>
  );
}

const EMPTY: Bookmark = { name: "", url: "" };

/** The whole list at once: a name and an address per row, a row is dragged to its place, "+" adds one. */
function BookmarksDialog({
  bookmarks,
  onClose,
}: {
  bookmarks: Bookmark[];
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const [rows, setRows] = useState<Bookmark[]>(bookmarks.length ? bookmarks : [EMPTY]);
  const set = (i: number, patch: Partial<Bookmark>) =>
    setRows((rows) => rows.map((r, n) => (n === i ? { ...r, ...patch } : r)));
  const move = useCallback(
    (from: number, to: number) => setRows((rows) => moveItem(rows, from, to)),
    [],
  );

  const save = useMutation({
    // A row with no address is dropped; an address typed without a scheme is taken as https; a
    // row with no name is called by its address.
    mutationFn: () =>
      api<Bookmark[]>(URL, {
        method: "PUT",
        body: JSON.stringify(
          rows
            .map((r) => ({ name: r.name.trim(), url: r.url.trim() }))
            .filter((r) => r.url)
            .map((r) => {
              const url = r.url.includes("://") ? r.url : `https://${r.url}`;
              return { name: r.name || url.replace(/^\w+:\/\//, ""), url };
            }),
        ),
      }),
    onSuccess: (saved) => {
      qc.setQueryData(KEY, saved);
      onClose();
    },
  });

  return (
    <FormDialog
      title="Bookmarks"
      description="Sites for quick access above the tabs. A click opens one in a new browser tab."
      wide
      onClose={onClose}
      onSubmit={() => save.mutate()}
      pending={save.isPending}
    >
      <div className="grid">
        {rows.map((row, i) => (
          <SortableRow
            key={i}
            index={i}
            onMove={move}
            onRemove={() => setRows(rows.filter((_, n) => n !== i))}
          >
            <Input
              aria-label="Name"
              // Narrower on a phone, so the address keeps most of the row.
              className="w-24 shrink-0 sm:w-40"
              value={row.name}
              onChange={(e) => set(i, { name: e.target.value })}
              placeholder="Zabbix"
            />
            <Input
              aria-label="Address"
              className="min-w-0 flex-1"
              value={row.url}
              onChange={(e) => set(i, { url: e.target.value })}
              placeholder="https://zabbix.example.com"
            />
          </SortableRow>
        ))}
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="mt-0.5 border-dashed text-muted-foreground"
          onClick={() => setRows([...rows, EMPTY])}
        >
          <Plus /> Add bookmark
        </Button>
      </div>
      <FormError
        message={save.error ? "Could not save: every address must be http:// or https://." : undefined}
      />
    </FormDialog>
  );
}
