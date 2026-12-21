"use client";

import { LayoutPanelLeft, MoreHorizontal, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";

import { ConfirmDialog, FormDialog } from "@/components/inventory/dialogs";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarSeparator,
} from "@/components/ui/sidebar";
import { errorText } from "@/lib/agent-files";
import { useHosts } from "@/lib/inventory";
import {
  type SavedLayout,
  useDeleteLayout,
  useLayouts,
  useOpenLayout,
  useRenameLayout,
} from "@/lib/layouts";
import { useWorkspace } from "@/lib/workspace-store";

/**
 * The saved layouts of the chosen group, in the sidebar footer: a click opens one in a new tab.
 * A layout belongs to the groups of its hosts; one without (existing) hosts shows in every group.
 */
export function LayoutList() {
  const all = useLayouts().data ?? [];
  const hosts = useHosts().data;
  const groupId = useWorkspace((s) => s.groupId);
  const groupOf = new Map(hosts?.map((h) => [h.id, h.group]));
  const layouts = all.filter((layout) => {
    const groups = (layout.data.hosts ?? []).flatMap((id) => groupOf.get(id) ?? []);
    return groupId === null || groups.length === 0 || groups.includes(groupId);
  });
  const open = useOpenLayout();
  const remove = useDeleteLayout();
  const [renaming, setRenaming] = useState<SavedLayout | null>(null);
  const [deleting, setDeleting] = useState<SavedLayout | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  if (layouts.length === 0) return null;

  return (
    <>
      <SidebarMenu className="max-h-40 overflow-y-auto">
        {layouts.map((layout) => (
          <SidebarMenuItem key={layout.id}>
            <SidebarMenuButton
              className="pr-8"
              title={`Open the layout "${layout.name}" in a new tab`}
              onClick={() => {
                setFailed(null);
                open(layout).catch(() => setFailed(layout.name));
              }}
            >
              <LayoutPanelLeft /> <span className="truncate">{layout.name}</span>
            </SidebarMenuButton>
            <DropdownMenu>
              <DropdownMenuTrigger
                render={
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    aria-label={`Actions for ${layout.name}`}
                    // Shown on hover; always on a touch screen, which has none.
                    className="absolute top-0.5 right-0.5 group-focus-within/menu-item:opacity-100 group-hover/menu-item:opacity-100 aria-expanded:opacity-100 md:opacity-0"
                  />
                }
              >
                <MoreHorizontal />
              </DropdownMenuTrigger>
              <DropdownMenuContent side="right" align="start" className="w-40">
                <DropdownMenuItem onClick={() => setRenaming(layout)}>
                  <Pencil /> Rename
                </DropdownMenuItem>
                <DropdownMenuItem variant="destructive" onClick={() => setDeleting(layout)}>
                  <Trash2 /> Delete
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </SidebarMenuItem>
        ))}
      </SidebarMenu>
      <SidebarSeparator className="mx-0" />
      {failed && (
        <p role="alert" className="px-2 text-xs text-destructive">
          Could not open “{failed}”.
        </p>
      )}
      {renaming && <RenameDialog layout={renaming} onClose={() => setRenaming(null)} />}
      {deleting && (
        <ConfirmDialog
          title={`Delete the layout "${deleting.name}"?`}
          description="Only the saved layout is deleted: open tabs, sessions and notes stay."
          confirmLabel="Delete"
          onConfirm={() => remove.mutateAsync(deleting.id)}
          onClose={() => setDeleting(null)}
        />
      )}
    </>
  );
}

function RenameDialog({ layout, onClose }: { layout: SavedLayout; onClose: () => void }) {
  const [name, setName] = useState(layout.name);
  const rename = useRenameLayout();
  return (
    <FormDialog
      title="Rename layout"
      onClose={onClose}
      pending={rename.isPending}
      onSubmit={() => rename.mutate({ layout, name }, { onSuccess: onClose })}
    >
      <Input
        autoFocus
        required
        value={name}
        maxLength={100}
        aria-label="Layout name"
        onChange={(e) => setName(e.target.value)}
      />
      {rename.isError && (
        <p role="alert" className="text-sm text-destructive">
          {errorText(rename.error)}
        </p>
      )}
    </FormDialog>
  );
}
