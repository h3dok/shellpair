"use client";

import {
  ChevronsUpDown,
  CircleUser,
  FileText,
  LogOut,
  Minus,
  Monitor,
  Moon,
  Palette,
  Plus,
  Settings,
  Sun,
  Terminal,
  Type,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { ConfirmDialog } from "@/components/inventory/dialogs";
import { UpdateButton } from "@/components/workspace/update-button";

import { Button } from "@/components/ui/button";
import { ButtonGroup } from "@/components/ui/button-group";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { SidebarMenu, SidebarMenuButton, SidebarMenuItem } from "@/components/ui/sidebar";
import { useLogout, useMe } from "@/lib/auth";
import {
  type FontKind,
  MAX_FONT_SIZE,
  MIN_FONT_SIZE,
  setFontSize,
  useFontSize,
} from "@/lib/font-size";
import { type Theme, setTheme, useTheme } from "@/lib/theme";
import { useUpdate } from "@/lib/update";
import { useWorkspace } from "@/lib/workspace-store";

const THEMES: { value: Theme; label: string; icon: React.ReactNode }[] = [
  { value: "system", label: "System", icon: <Monitor /> },
  { value: "light", label: "Light", icon: <Sun /> },
  { value: "dark", label: "Dark", icon: <Moon /> },
];

/**
 * The user at the bottom of the sidebar (the "nav-user" pattern): settings, session history, the
 * per-device look of the app (theme, text size of the interface, the terminals and the editor)
 * and sign out. Beside it, the updates.
 */
export function UserMenu() {
  const router = useRouter();
  const me = useMe();
  const logout = useLogout();
  const [signingOut, setSigningOut] = useState(false);
  const openSettings = useWorkspace((s) => s.openSettings);
  const version = useUpdate().data?.version;
  const name = me.data?.username ?? "";

  return (
    <>
    <SidebarMenu>
      <SidebarMenuItem className="flex items-center gap-1">
        <DropdownMenu>
          <DropdownMenuTrigger render={<SidebarMenuButton className="data-popup-open:bg-sidebar-accent" />}>
            <CircleUser />
            <span className="truncate font-medium">{name}</span>
            <ChevronsUpDown className="ml-auto text-muted-foreground" />
          </DropdownMenuTrigger>
          <DropdownMenuContent side="top" align="start" sideOffset={8} className="w-72">
            <DropdownMenuGroup>
              <DropdownMenuLabel>{name}</DropdownMenuLabel>
              {version && <DropdownMenuLabel>ShellPair {version}</DropdownMenuLabel>}
            </DropdownMenuGroup>
            <DropdownMenuSeparator />
            <DropdownMenuGroup>
              <DropdownMenuItem onClick={openSettings}>
                <Settings /> Settings
              </DropdownMenuItem>
            </DropdownMenuGroup>
            <DropdownMenuSeparator />
            <DropdownMenuGroup>
              <ThemeRow />
              <SizeRow kind="app" label="Text size" icon={<Type />} />
              <SizeRow kind="terminal" label="Terminal" icon={<Terminal />} />
              <SizeRow kind="editor" label="Editor" icon={<FileText />} />
            </DropdownMenuGroup>
            <DropdownMenuSeparator />
            <DropdownMenuGroup>
              <DropdownMenuItem onClick={() => setSigningOut(true)}>
                <LogOut /> Sign out
              </DropdownMenuItem>
            </DropdownMenuGroup>
          </DropdownMenuContent>
        </DropdownMenu>
        <UpdateButton />
      </SidebarMenuItem>
    </SidebarMenu>
    {signingOut && (
      <ConfirmDialog
        title="Sign out?"
        description="You will need to sign in again to get back to your hosts."
        confirmLabel="Sign out"
        onConfirm={() => logout.mutateAsync().then(() => router.replace("/login"))}
        onClose={() => setSigningOut(false)}
      />
    )}
    </>
  );
}

function ThemeRow() {
  const theme = useTheme();
  return (
    <DropdownMenuItem className="py-1" closeOnClick={false}>
      <Palette />
      Theme
      <Tabs value={theme} onValueChange={(value) => setTheme(value as Theme)} className="ml-auto gap-0">
        <TabsList className="group-data-horizontal/tabs:h-6 p-px">
          {THEMES.map((t) => (
            <TabsTrigger key={t.value} value={t.value} aria-label={t.label} title={t.label} className="min-w-8 px-2">
              {t.icon}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>
    </DropdownMenuItem>
  );
}

/** `−  13  +`: one px per click, within `MIN_FONT_SIZE`..`MAX_FONT_SIZE`. */
function SizeRow({ kind, label, icon }: { kind: FontKind; label: string; icon: React.ReactNode }) {
  const size = useFontSize(kind);
  return (
    <DropdownMenuItem className="py-1" closeOnClick={false}>
      {icon}
      {label}
      <ButtonGroup className="ml-auto items-center">
        <Button
          type="button"
          size="icon-xs"
          variant="outline"
          aria-label={`${label}: smaller`}
          disabled={size <= MIN_FONT_SIZE}
          onClick={() => setFontSize(kind, size - 1)}
        >
          <Minus />
        </Button>
        <span
          className="flex h-6 w-10 items-center justify-center border-y text-xs tabular-nums"
          aria-live="polite"
        >
          {size}px
        </span>
        <Button
          type="button"
          size="icon-xs"
          variant="outline"
          aria-label={`${label}: larger`}
          disabled={size >= MAX_FONT_SIZE}
          onClick={() => setFontSize(kind, size + 1)}
        >
          <Plus />
        </Button>
      </ButtonGroup>
    </DropdownMenuItem>
  );
}
