"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { Logo } from "@/components/logo";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { errorText } from "@/lib/agent-files";
import { httpStatus } from "@/lib/api";
import { useLogin, useMe, useNeedsSetup } from "@/lib/auth";

export default function LoginPage() {
  const router = useRouter();
  const login = useLogin();
  const needsSetup = useNeedsSetup();
  // Someone already signed in has nothing to do here.
  const me = useMe();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");

  useEffect(() => {
    if (needsSetup.data) router.replace("/setup");
  }, [needsSetup.data, router]);
  useEffect(() => {
    if (me.data) router.replace("/");
  }, [me.data, router]);

  // No form until it is known that nobody is signed in: it would flash before the redirect.
  if (me.isPending || me.data) return null;

  return (
    <div className="flex h-full items-center justify-center bg-sidebar p-4">
      <Card className="w-full max-w-sm">
        <CardHeader>
          <Logo className="mb-2 size-9" />
          <CardTitle>Sign in to ShellPair</CardTitle>
        </CardHeader>
        <CardContent>
          <form
            className="grid gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              login.mutate({ username, password }, { onSuccess: () => router.replace("/") });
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
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </div>
            {login.isError && (
              <p role="alert" className="text-sm text-destructive">
                {/* Too many failed tries: the server says how long to wait. */}
                {httpStatus(login.error) === 429
                  ? errorText(login.error)
                  : "Invalid username or password."}
              </p>
            )}
            <Button type="submit" disabled={login.isPending}>
              {login.isPending ? "Signing in…" : "Sign in"}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
