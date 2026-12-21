"use client";

import { Loader2 } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useSession } from "@/lib/agent";
import { snapshot, useLayouts, useSaveLayout } from "@/lib/layouts";
import { type SessionTab, useWorkspace } from "@/lib/workspace-store";

/** Asks for the name a session tab's layout is saved under (opened from the session bar). */
export function SaveLayoutDialog() {
  const tabId = useWorkspace((s) => s.savingLayout);
  const tab = useWorkspace((s) => s.tabs.find((t) => t.id === tabId));
  const close = () => useWorkspace.getState().setSavingLayout(null);
  return (
    <Dialog disablePointerDismissal open={!!tab} onOpenChange={(open) => !open && close()}>
      <DialogContent className="sm:max-w-md">{tab && <SaveLayoutForm tab={tab} onDone={close} />}</DialogContent>
    </Dialog>
  );
}

function SaveLayoutForm({ tab, onDone }: { tab: SessionTab; onDone: () => void }) {
  const session = useSession(tab.id).data;
  const layouts = useLayouts().data ?? [];
  const save = useSaveLayout();
  const [value, setValue] = useState(tab.savedAs ?? "");
  // The server stores the name with single spaces; compare the same way.
  const name = value.split(/\s+/).filter(Boolean).join(" ");
  const exists = layouts.some((l) => l.name === name);

  return (
    <form
      className="contents"
      onSubmit={(e) => {
        e.preventDefault();
        if (!session || !name) return;
        save.mutate(
          { name, data: snapshot(tab, session) },
          {
            onSuccess: (saved) => {
              useWorkspace.getState().setSavedAs(tab.id, saved.name);
              onDone();
            },
          },
        );
      }}
    >
      <DialogHeader>
        <DialogTitle>Save as a layout</DialogTitle>
        <DialogDescription>
          The hosts of this tab, its terminals, SFTP, agent chat and notes, arranged as they are now.
          Opening the layout later starts a new session; the conversation is not part of it.
        </DialogDescription>
      </DialogHeader>
      <Input
        autoFocus
        value={value}
        maxLength={100}
        placeholder="Name"
        aria-label="Layout name"
        onChange={(e) => setValue(e.target.value)}
      />
      {exists && (
        <p className="text-xs text-muted-foreground">
          You have a layout with this name: it will be replaced. Type another name to save a new one.
        </p>
      )}
      {save.isError && (
        <p role="alert" className="text-sm text-destructive">
          Could not save the layout.
        </p>
      )}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" disabled={!session || !name || save.isPending}>
          {save.isPending && <Loader2 className="animate-spin" />}
          {exists ? "Replace" : "Save"}
        </Button>
      </DialogFooter>
    </form>
  );
}
