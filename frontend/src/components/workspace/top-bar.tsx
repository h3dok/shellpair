"use client";

import { Check, Copy, KeyRound, NotebookPen, Plus } from "lucide-react";
import { useState } from "react";

import { SshKeyDialog } from "@/components/inventory/dialogs";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { SidebarTrigger, useSidebar } from "@/components/ui/sidebar";
import { BookmarksBar } from "@/components/workspace/bookmarks-bar";
import { copyText } from "@/components/workspace/copied-notice";
import { UpdateButton } from "@/components/workspace/update-button";
import { errorText } from "@/lib/agent-files";
import { type SshKey, useSshKeys } from "@/lib/inventory";
import { useQuickNote } from "@/lib/notes";
import { useSessionTabs } from "@/lib/sessions";

/**
 * The first row of the content, level with the sidebar's header: the bookmarks, and on the right
 * the quick access, what is at hand whatever tab is in front. The controls of the tab itself are
 * a row below, in the tab bar. It has the sidebar's background and buttons without a border: with
 * the sidebar's header it is one strip of the app, and what is below is the work area.
 */
export function TopBar() {
  // The button that hides the sidebar lives in the sidebar; while that is hidden it is here, at
  // the same place of the window.
  const sidebar = useSidebar();
  const sidebarShown = sidebar.isMobile ? sidebar.openMobile : sidebar.open;
  return (
    <div className="flex h-8 shrink-0 items-center border-b bg-sidebar text-sidebar-foreground">
      {!sidebarShown && <SidebarTrigger size="icon-sm" className="mx-0.5" />}
      <BookmarksBar />
      <div
        role="toolbar"
        aria-label="Quick access"
        className="flex h-full shrink-0 items-center gap-1 border-l px-1"
      >
        <UpdateButton />
        {/* Of no use on a phone: no SSH client there to paste a key into, no room to write a note. */}
        {!sidebar.isMobile && (
          <>
            <SshKeysMenu />
            <QuickNoteButton />
          </>
        )}
      </div>
    </div>
  );
}

/**
 * The SSH keys by name; a click copies the public half (the private one never leaves the backend),
 * the menu closes and the button says "Copied" for a moment. "New key" opens the same dialog as
 * Settings.
 */
function SshKeysMenu() {
  const keys = useSshKeys().data;
  const [result, setResult] = useState<"copied" | "failed" | null>(null);
  const [adding, setAdding] = useState(false);
  const copy = async (key: SshKey) => {
    setResult((await copyText(key.public_key)) ? "copied" : "failed");
    setTimeout(() => setResult(null), 1500);
  };
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger
          render={
            <Button
              size="xs"
              variant={result === "failed" ? "destructive" : "ghost"}
              title={result === "failed" ? "Could not access the clipboard" : "Copy a public SSH key"}
            />
          }
        >
          {result === "copied" ? (
            <>
              <Check /> Copied
            </>
          ) : (
            <>
              <KeyRound /> My keys
            </>
          )}
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-auto max-w-72">
          <DropdownMenuGroup>
            <DropdownMenuLabel>Copy public key</DropdownMenuLabel>
            {keys?.map((key) => (
              <DropdownMenuItem key={key.id} title={key.fingerprint} onClick={() => void copy(key)}>
                <KeyRound /> <span className="truncate">{key.name}</span>
                <DropdownMenuShortcut className="pl-3">
                  <Copy />
                </DropdownMenuShortcut>
              </DropdownMenuItem>
            ))}
          </DropdownMenuGroup>
          {keys?.length !== 0 && <DropdownMenuSeparator />}
          <DropdownMenuItem onClick={() => setAdding(true)}>
            <Plus /> New key
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      {adding && <SshKeyDialog onClose={() => setAdding(false)} />}
    </>
  );
}

/** A new draft note, ready to type into; it becomes a file of the notes with "Save as…". */
function QuickNoteButton() {
  const quickNote = useQuickNote();
  const { openNoteTab } = useSessionTabs();
  return (
    <Button
      size="xs"
      variant={quickNote.isError ? "destructive" : "ghost"}
      disabled={quickNote.isPending}
      title={quickNote.isError ? errorText(quickNote.error) : "New note: a draft until you save it"}
      onClick={() => quickNote.mutate(undefined, { onSuccess: (path) => void openNoteTab(path) })}
    >
      <NotebookPen /> Quick note
    </Button>
  );
}
