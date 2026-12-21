"use client";

import { Loader2 } from "lucide-react";
import dynamic from "next/dynamic";

/** How long after the last keystroke the editors that save themselves do it. */
export const AUTOSAVE_MS = 500;

/** The editor in a chunk of its own (highlighter and editor are big, needed once a file opens). */
export const WorkspaceEditor = dynamic(
  () => import("./workspace-editor").then((m) => m.WorkspaceEditor),
  {
    ssr: false,
    loading: () => <Loader2 className="m-3 size-4 animate-spin text-muted-foreground" />,
  },
);
