"use client";

import { SaveLayoutDialog } from "@/components/session/save-layout-dialog";
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import { AppSidebar } from "@/components/workspace/app-sidebar";
import { SIDEBAR_DEFAULT } from "@/components/workspace/sidebar-resizer";
import { TabArea } from "@/components/workspace/tab-area";
import { useWorkspace } from "@/lib/workspace-store";

/**
 * Two blocks: the sidebar (group switcher + host tree) and the content (dynamic session tabs).
 * The agent chat lives inside a tab, not beside the content. The sidebar can be resized by its
 * edge and hidden with the button in its top left corner (Ctrl+B); hidden, the button is at the
 * same place, in the top bar.
 */
export function WorkspaceShell() {
  const sidebarWidth = useWorkspace((s) => s.sidebarWidth);
  return (
    <SidebarProvider
      className="h-full min-h-0"
      style={{ "--sidebar-width": `${sidebarWidth ?? SIDEBAR_DEFAULT}px` } as React.CSSProperties}
    >
      <AppSidebar />
      <SidebarInset className="min-h-0 min-w-0 bg-sidebar">
        <TabArea />
      </SidebarInset>
      <SaveLayoutDialog />
    </SidebarProvider>
  );
}
