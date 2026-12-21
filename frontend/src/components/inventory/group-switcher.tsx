"use client";

import { Check, ChevronsUpDown, Layers, Pencil, Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { ConfirmDialog, GroupDialog } from "@/components/inventory/dialogs";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { inventoryApi, useGroups } from "@/lib/inventory";
import { useWorkspace } from "@/lib/workspace-store";

type DialogState = { kind: "create" } | { kind: "edit"; id: number } | { kind: "delete" };

/** Group picker at the top of the sidebar (the "team switcher" pattern of sidebar-07). */
export function GroupSwitcher() {
  const groups = useGroups();
  const groupId = useWorkspace((s) => s.groupId);
  const setGroup = useWorkspace((s) => s.setGroup);
  const [dialog, setDialog] = useState<DialogState | null>(null);

  const list = groups.data ?? [];
  const active = list.find((g) => g.id === groupId);

  // Fall back to the first group when nothing (or a deleted group) is selected.
  useEffect(() => {
    if (!groups.data) return;
    if (!groups.data.some((g) => g.id === groupId)) setGroup(groups.data[0]?.id ?? null);
  }, [groups.data, groupId, setGroup]);

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger
          render={
            // Outlined like a select, so it reads as something to click, not as a title.
            <Button
              variant="outline"
              title="Switch group"
              className="w-full justify-start font-normal"
            />
          }
        >
          <Layers className="shrink-0 text-muted-foreground" />
          <span className="truncate">{active?.name ?? "Create a group"}</span>
          <ChevronsUpDown className="ml-auto shrink-0 text-muted-foreground" />
        </DropdownMenuTrigger>
        <DropdownMenuContent className="min-w-56" align="start" side="bottom" sideOffset={4}>
          <DropdownMenuGroup>
            <DropdownMenuLabel>Groups</DropdownMenuLabel>
            {list.map((g) => (
              <DropdownMenuItem key={g.id} onClick={() => setGroup(g.id)}>
                <span className="flex-1 truncate">{g.name}</span>
                {g.id === groupId && <Check />}
              </DropdownMenuItem>
            ))}
          </DropdownMenuGroup>
          <DropdownMenuSeparator />
          <DropdownMenuItem onClick={() => setDialog({ kind: "create" })}>
            <Plus /> Add group
          </DropdownMenuItem>
          {active && (
            <>
              <DropdownMenuItem onClick={() => setDialog({ kind: "edit", id: active.id })}>
                <Pencil /> Edit {active.name}
              </DropdownMenuItem>
              <DropdownMenuItem variant="destructive" onClick={() => setDialog({ kind: "delete" })}>
                <Trash2 /> Delete {active.name}
              </DropdownMenuItem>
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>

      {dialog?.kind === "create" && (
        <GroupDialog onClose={() => setDialog(null)} onSaved={(g) => setGroup(g.id)} />
      )}
      {dialog?.kind === "edit" && (
        <GroupDialog groupId={dialog.id} onClose={() => setDialog(null)} />
      )}
      {dialog?.kind === "delete" && active && (
        <ConfirmDialog
          title={`Delete group ${active.name}?`}
          description={
            `This permanently deletes the group with ${active.node_count} folder(s), ` +
            `${active.host_count} host(s) and its credentials.`
          }
          confirmLabel="Delete"
          onConfirm={async () => {
            await inventoryApi.remove("groups", active.id);
            setGroup(null);
          }}
          onClose={() => setDialog(null)}
        />
      )}
    </>
  );
}
