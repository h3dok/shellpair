"use client";

import { FolderTree, History, Plus, SquareTerminal } from "lucide-react";
import { useState } from "react";

import { GroupDialog } from "@/components/inventory/dialogs";

import { GroupSwitcher } from "@/components/inventory/group-switcher";
import { HostTree } from "@/components/inventory/host-tree";
import { NotesPanel } from "@/components/notes/notes-panel";
import { SessionHistory } from "@/components/session/session-history";
import { Button } from "@/components/ui/button";
import {
  Sidebar,
  SidebarFooter,
  SidebarTrigger,
} from "@/components/ui/sidebar";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { LayoutList } from "@/components/workspace/layout-list";
import { SidebarPanelHeader } from "@/components/workspace/panel-header";
import { SidebarResizer } from "@/components/workspace/sidebar-resizer";
import { UserMenu } from "@/components/workspace/user-menu";
import { useGroups } from "@/lib/inventory";
import { useReloadAfterUpdate } from "@/lib/update";
import { useWorkspace } from "@/lib/workspace-store";
import { cn } from "cn";

const VIEWS = [
  { value: "hosts", label: "Hosts", icon: SquareTerminal },
  { value: "notes", label: "Notes", icon: FolderTree },
  { value: "history", label: "Session history", icon: History },
] as const;

/**
 * A header level with the top bar: the button that hides the sidebar in its left corner (the top
 * bar shows it at the same place while the sidebar is hidden), at the right edge the tabs that
 * pick what the sidebar shows: the hosts (group switcher and the group's tree), the user's notes
 * or the session history.
 */
export function AppSidebar() {
  const groups = useGroups();
  const groupId = useWorkspace((s) => s.groupId);
  const view = useWorkspace((s) => s.sidebarView);
  const setView = useWorkspace((s) => s.setSidebarView);
  const setGroup = useWorkspace((s) => s.setGroup);
  const [creating, setCreating] = useState(false);
  // Here and not in the update button: on a small screen a closed sidebar unmounts its content.
  useReloadAfterUpdate();

  return (
    <Sidebar>
      <div className="flex h-8 shrink-0 items-center justify-between border-b px-0.5">
        <SidebarTrigger size="icon-sm" />
        <Tabs value={view} onValueChange={(v) => setView(v as typeof view)}>
          <TabsList className="group-data-horizontal/tabs:h-6 p-px">
            {VIEWS.map(({ value, label, icon: Icon }) => (
              <TabsTrigger key={value} value={value} aria-label={label} title={label} className="min-w-10 px-3">
                <Icon />
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>
      </div>
      {/* The hosts stay mounted; the notes tree measures itself, so it is mounted when shown. */}
      <div className={cn("flex min-h-0 flex-1 flex-col", view !== "hosts" && "hidden")}>
        {groupId !== null ? (
          <HostTree groupId={groupId} switcher={<GroupSwitcher />} />
        ) : (
          <>
            <SidebarPanelHeader>
              <GroupSwitcher />
            </SidebarPanelHeader>
            {groups.data?.length === 0 && (
              <div className="grid justify-items-center gap-3 px-4 py-6 text-center text-sm text-muted-foreground">
                Hosts live in groups: create one to start adding them.
                <Button variant="outline" onClick={() => setCreating(true)}>
                  <Plus /> Create a group
                </Button>
              </div>
            )}
          </>
        )}
      </div>
      {view === "notes" && <NotesPanel />}
      {view === "history" && <SessionHistory />}
      <SidebarFooter className="border-t">
        <LayoutList />
        <UserMenu />
      </SidebarFooter>
      {creating && (
        <GroupDialog onClose={() => setCreating(false)} onSaved={(g) => setGroup(g.id)} />
      )}
      <SidebarResizer />
    </Sidebar>
  );
}
