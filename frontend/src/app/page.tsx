"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { WorkspaceShell } from "@/components/workspace/workspace-shell";
import { useMe } from "@/lib/auth";

export default function Home() {
  const router = useRouter();
  const me = useMe();

  useEffect(() => {
    if (me.isError) router.replace("/login");
  }, [me.isError, router]);

  if (!me.data) return null;
  return <WorkspaceShell />;
}
