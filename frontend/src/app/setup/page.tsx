"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { Logo } from "@/components/logo";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError } from "@/lib/api";
import { useNeedsSetup, useSetup } from "@/lib/auth";

export default function SetupPage() {
  const router = useRouter();
  const needsSetup = useNeedsSetup();
  const setup = useSetup();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");

  useEffect(() => {
    if (needsSetup.data === false) router.replace("/login");
  }, [needsSetup.data, router]);

  if (!needsSetup.data) return null;

  const mismatch = confirm !== "" && password !== confirm;
  const error =
    setup.error instanceof ApiError
      ? ((setup.error.body as { detail?: string } | null)?.detail ?? "Could not create the user.")
      : setup.isError
        ? "Could not create the user."
        : null;

  return (
    <div className="flex h-full items-center justify-center bg-sidebar p-4">
      <Card className="w-full max-w-sm">
        <CardHeader>
          <Logo className="mb-2 size-9" />
          <CardTitle>Welcome to ShellPair</CardTitle>
          <CardDescription>Create your user. You will sign in to ShellPair with it.</CardDescription>
        </CardHeader>
        <CardContent>
          <form
            className="grid gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (mismatch) return;
              setup.mutate({ username, password }, { onSuccess: () => router.replace("/") });
            }}
          >
            <div className="grid gap-2">
              <Label htmlFor="username">Username</Label>
              <Input
                id="username"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
              />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="password">Password</Label>
              <Input
                id="password"
                type="password"
                autoComplete="new-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="confirm">Confirm password</Label>
              <Input
                id="confirm"
                type="password"
                autoComplete="new-password"
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
                required
              />
            </div>
            {(mismatch || error) && (
              <p role="alert" className="text-sm text-destructive">
                {mismatch ? "Passwords do not match." : error}
              </p>
            )}
            <Button type="submit" disabled={setup.isPending || mismatch}>
              {setup.isPending ? "Creating…" : "Create user"}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
