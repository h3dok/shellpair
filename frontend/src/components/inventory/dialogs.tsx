"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { cn } from "cn";
import { Check, Loader2, Plus, X } from "lucide-react";
import { useRef, useState } from "react";

import { WEB_ICONS, WebIcon } from "@/components/inventory/host-icons";
import { SortableRow, moveItem } from "@/components/sortable-row";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import type { WebLink } from "@/lib/api";
import {
  type AuthType,
  type Credential,
  type Folder,
  type Group,
  type Host,
  fieldErrors,
  inventoryApi,
  loginLabel,
  useAllHosts,
  useCredentials,
  useGroup,
  useGroups,
  useHost,
  useInventoryMutation,
  useSshKeys,
} from "@/lib/inventory";

// --- Shared bits ----------------------------------------------------------------------------

export function Field({
  id,
  label,
  error,
  hint,
  children,
}: {
  id: string;
  label: string;
  error?: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children}
      {hint && !error && <p className="text-xs text-muted-foreground">{hint}</p>}
      {error && (
        <p id={`${id}-error`} className="text-xs text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}

export function FormError({ message }: { message?: string }) {
  if (!message) return null;
  return (
    <p role="alert" className="text-sm text-destructive">
      {message}
    </p>
  );
}

export function FormDialog({
  title,
  description,
  onClose,
  onSubmit,
  pending,
  submitLabel = "Save",
  extraActions,
  wide,
  children,
}: {
  title: string;
  description?: string;
  onClose: () => void;
  onSubmit: () => void;
  pending: boolean;
  submitLabel?: string;
  extraActions?: React.ReactNode;
  wide?: boolean;
  children: React.ReactNode;
}) {
  return (
    // No dialog of the app closes on a click beside it: a missed click would lose what was typed.
    <Dialog disablePointerDismissal open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        // One column of the dialog's own width: a long unbroken line is cut, it does not widen it.
        className={cn("max-h-[90dvh] grid-cols-1 overflow-y-auto", wide ? "sm:max-w-2xl" : "sm:max-w-lg")}
      >
        <form
          className="grid grid-cols-1 gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            onSubmit();
          }}
        >
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            {description && <DialogDescription>{description}</DialogDescription>}
          </DialogHeader>
          {children}
          <DialogFooter>
            {extraActions}
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={pending}>
              {pending && <Loader2 className="animate-spin" />}
              {submitLabel}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

// --- Group ----------------------------------------------------------------------------------

export function GroupDialog({
  groupId,
  onClose,
  onSaved,
}: {
  groupId?: number;
  onClose: () => void;
  onSaved?: (group: { id: number }) => void;
}) {
  const existing = useGroup(groupId ?? null);
  // The form takes its text once and the agent writes the description too: not from the cache.
  if (groupId && !(existing.data && existing.isFetchedAfterMount)) return null;
  return <GroupForm group={existing.data} onClose={onClose} onSaved={onSaved} />;
}

function GroupForm({
  group,
  onClose,
  onSaved,
}: {
  group?: Group;
  onClose: () => void;
  onSaved?: (group: { id: number }) => void;
}) {
  const [name, setName] = useState(group?.name ?? "");
  const [description, setDescription] = useState(group?.description ?? "");
  const save = useInventoryMutation((data: Partial<Group> & { description_was?: string }) =>
    inventoryApi.save("groups", data));
  const errors = fieldErrors(save.error);

  return (
    <FormDialog
      title={group ? "Edit group" : "New group"}
      onClose={onClose}
      pending={save.isPending}
      onSubmit={() =>
        save.mutate(
          {
            id: group?.id,
            name,
            // Only when edited, with the text it started from: the agent may have changed it since.
            ...(description !== (group?.description ?? "") && {
              description,
              description_was: group?.description,
            }),
          },
          {
            onSuccess: (saved) => {
              onSaved?.(saved as { id: number });
              onClose();
            },
          },
        )
      }
    >
      <Field id="group-name" label="Name" error={errors.name}>
        <Input id="group-name" value={name} onChange={(e) => setName(e.target.value)} required autoFocus />
      </Field>
      <Field
        id="group-description"
        label="Description (optional)"
        error={errors.description}
        hint="What these hosts are for and how they are connected. The agent reads this and keeps it up to date."
      >
        <Textarea
          id="group-description"
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          rows={3}
        />
      </Field>
      <FormError message={errors._} />
    </FormDialog>
  );
}

/** Moves a folder (with everything inside) or a host to the root of another group. */
export function MoveToGroupDialog({
  type,
  id,
  name,
  groupId,
  onClose,
}: {
  type: "node" | "host";
  id: number;
  name: string;
  /** The group it is in now. */
  groupId: number;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const groups = (useGroups().data ?? []).filter((g) => g.id !== groupId);
  const [chosen, setChosen] = useState<string | null>(null);
  const target = chosen ?? String(groups[0]?.id ?? "");
  const move = useInventoryMutation((to: number) => inventoryApi.moveToGroup(type, id, to));
  const items = groups.map((g) => ({ value: String(g.id), label: g.name }));

  return (
    <FormDialog
      title={`Move ${name} to another group`}
      description={type === "node" ? "The folder moves with everything inside." : undefined}
      onClose={onClose}
      pending={move.isPending}
      submitLabel="Move"
      onSubmit={() =>
        move.mutate(Number(target), {
          onSuccess: () => {
            void qc.invalidateQueries({ queryKey: ["host-status"] });
            onClose();
          },
        })
      }
    >
      <Field id="move-group" label="Group">
        <Select items={items} value={target} onValueChange={(v) => setChosen(v as string)}>
          <SelectTrigger id="move-group" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent alignItemWithTrigger={false}>
            {items.map((i) => (
              <SelectItem key={i.value} value={i.value}>
                {i.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>
      <FormError message={fieldErrors(move.error)._} />
    </FormDialog>
  );
}

// --- Folder ---------------------------------------------------------------------------------

export function FolderDialog({
  groupId,
  parentId,
  folder,
  onClose,
}: {
  groupId: number;
  parentId?: number | null;
  folder?: { id: number; name: string };
  onClose: () => void;
}) {
  const [name, setName] = useState(folder?.name ?? "");
  const save = useInventoryMutation((data: Partial<Folder>) => inventoryApi.save("nodes", data));
  const errors = fieldErrors(save.error);

  return (
    <FormDialog
      title={folder ? "Rename folder" : "New folder"}
      onClose={onClose}
      pending={save.isPending}
      onSubmit={() =>
        save.mutate(
          folder
            ? { id: folder.id, name }
            : { group: groupId, parent: parentId ?? null, name },
          { onSuccess: onClose },
        )
      }
    >
      <Field id="folder-name" label="Name" error={errors.name}>
        <Input id="folder-name" value={name} onChange={(e) => setName(e.target.value)} required autoFocus />
      </Field>
      <FormError message={errors._ ?? errors.parent} />
    </FormDialog>
  );
}

// --- Host -----------------------------------------------------------------------------------

type HostDialogProps = {
  hostId?: number;
  /** Create a new host filled in from this one (same folder, login and jump host; empty notes). */
  cloneId?: number;
  defaults?: { groupId: number; nodeId?: number | null };
  onClose: () => void;
};

export function HostDialog({ hostId, cloneId, defaults, onClose }: HostDialogProps) {
  const existing = useHost(hostId ?? cloneId ?? null);
  // The form takes its text once and the agent writes the notes too: not from the cache.
  if ((hostId || cloneId) && !(existing.data && existing.isFetchedAfterMount)) return null;
  return (
    <HostForm
      host={hostId ? existing.data : undefined}
      template={cloneId ? existing.data : undefined}
      defaults={defaults}
      onClose={onClose}
    />
  );
}

// --- Login (user name + password or key) ----------------------------------------------------

type LoginDraft = { username: string; authType: AuthType; secret: string; sshKeyId: string };
const EMPTY_LOGIN: LoginDraft = { username: "", authType: "password", secret: "", sshKeyId: "" };

function loginPayload(d: LoginDraft) {
  return {
    username: d.username,
    auth_type: d.authType,
    ...(d.authType === "key" ? { ssh_key: d.sshKeyId ? Number(d.sshKeyId) : null } : { secret: d.secret }),
  };
}

function LoginFields({
  draft,
  onChange,
  errors,
  editing,
}: {
  draft: LoginDraft;
  onChange: (draft: LoginDraft) => void;
  errors: Record<string, string>;
  editing?: boolean;
}) {
  const sshKeys = useSshKeys().data ?? [];
  const set = (patch: Partial<LoginDraft>) => onChange({ ...draft, ...patch });
  return (
    <>
      <div className="grid grid-cols-2 gap-3">
        <Field id="cred-user" label="Username" error={errors.username}>
          <Input
            id="cred-user"
            value={draft.username}
            onChange={(e) => set({ username: e.target.value })}
            placeholder="root"
            autoComplete="off"
          />
        </Field>
        <Field id="cred-type" label="Auth" error={errors.auth_type}>
          <Select
            items={AUTH_TYPES}
            value={draft.authType}
            onValueChange={(v) => set({ authType: v as AuthType })}
          >
            <SelectTrigger id="cred-type" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent alignItemWithTrigger={false}>
              {AUTH_TYPES.map((o) => (
                <SelectItem key={o.value} value={o.value}>
                  {o.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
      </div>
      {draft.authType === "password" ? (
        <Field
          id="cred-secret"
          label="Password"
          error={errors.secret}
          hint={editing ? "Leave empty to keep the current password." : undefined}
        >
          <Input
            id="cred-secret"
            type="password"
            value={draft.secret}
            onChange={(e) => set({ secret: e.target.value })}
            autoComplete="new-password"
          />
        </Field>
      ) : (
        <Field
          id="cred-key"
          label="SSH key"
          error={errors.ssh_key}
          hint={
            sshKeys.length === 0
              ? "No keys yet: generate or import one in Settings (bottom of the sidebar)."
              : "The key must already be in ~/.ssh/authorized_keys on the host. Copy its public half from My keys in the top bar."
          }
        >
          <Select
            items={[
              { value: "", label: "Choose a key…" },
              ...sshKeys.map((k) => ({ value: String(k.id), label: k.name })),
            ]}
            value={draft.sshKeyId}
            onValueChange={(v) => set({ sshKeyId: v ?? "" })}
          >
            <SelectTrigger id="cred-key" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent alignItemWithTrigger={false}>
              <SelectItem value="">Choose a key…</SelectItem>
              {sshKeys.map((k) => (
                <SelectItem key={k.id} value={String(k.id)}>
                  {k.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
      )}
    </>
  );
}

/** Create or edit a login on its own (Settings); hosts pick it from their form. */
export function LoginDialog({ login, onClose }: { login?: Credential; onClose: () => void }) {
  const [draft, setDraft] = useState<LoginDraft>(
    login
      ? {
          username: login.username,
          authType: login.auth_type,
          secret: "",
          sshKeyId: login.ssh_key ? String(login.ssh_key) : "",
        }
      : EMPTY_LOGIN,
  );
  const save = useInventoryMutation((data: Record<string, unknown>) =>
    inventoryApi.save("credentials", data),
  );
  const errors = fieldErrors(save.error);

  return (
    <FormDialog
      title={login ? `Edit ${login.username}` : "New login"}
      description={
        login && login.host_count > 0
          ? `Used by ${login.host_count} host(s): they all pick up the change.`
          : "Stored encrypted and never shown to the agent."
      }
      onClose={onClose}
      pending={save.isPending}
      onSubmit={() => save.mutate({ id: login?.id, ...loginPayload(draft) }, { onSuccess: onClose })}
    >
      <LoginFields draft={draft} onChange={setDraft} errors={errors} editing={!!login} />
      <FormError message={errors._} />
    </FormDialog>
  );
}

const NEW_CREDENTIAL = "new";
const DIRECT = "direct";
const AUTH_TYPES = [
  { value: "password", label: "Password" },
  { value: "key", label: "SSH key" },
];
const KEY_MODES = [
  { value: "generate", label: "Generate a new key (ed25519)" },
  { value: "import", label: "Import an existing private key" },
];

const NEW_LINK: WebLink = { url: "", icon: "globe" };
const ICON_ITEMS = Object.entries(WEB_ICONS).map(([value, { label }]) => ({ value, label }));

/**
 * The host's web interfaces, as the bookmarks are edited: an icon and an address per row, a row
 * is dragged to its place by its grip. A row with no address is not saved.
 */
function WebLinks({
  links,
  onChange,
  error,
}: {
  links: WebLink[];
  onChange: (links: WebLink[]) => void;
  error?: string;
}) {
  const set = (i: number, patch: Partial<WebLink>) =>
    onChange(links.map((l, n) => (n === i ? { ...l, ...patch } : l)));
  return (
    <Field
      id="host-web-0"
      label="Web"
      error={error && "Enter http:// or https:// addresses."}
      hint="Shown as icons in the host tree."
    >
      <div className="grid">
        {links.map((link, i) => (
          <SortableRow
            key={i}
            index={i}
            onMove={(from, to) => onChange(moveItem(links, from, to))}
            onRemove={() => onChange(links.filter((_, n) => n !== i))}
          >
            <Select
              items={ICON_ITEMS}
              value={link.icon}
              onValueChange={(v) => set(i, { icon: v ?? "globe" })}
            >
              <SelectTrigger aria-label="Icon">
                <SelectValue>{(v: string) => <WebIcon name={v} />}</SelectValue>
              </SelectTrigger>
              <SelectContent alignItemWithTrigger={false} align="start">
                {ICON_ITEMS.map((item) => (
                  <SelectItem key={item.value} value={item.value}>
                    <span className="flex items-center gap-2">
                      <WebIcon name={item.value} />
                      {item.label}
                    </span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Input
              id={`host-web-${i}`}
              className="flex-1"
              value={link.url}
              onChange={(e) => set(i, { url: e.target.value })}
              placeholder="https://zabbix.example.com"
            />
          </SortableRow>
        ))}
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="mt-0.5 border-dashed text-muted-foreground"
          onClick={() => onChange([...links, NEW_LINK])}
        >
          <Plus /> Add link
        </Button>
      </div>
    </Field>
  );
}

function HostForm({
  host,
  template,
  defaults,
  onClose,
}: {
  host?: Host;
  /** A host to copy the fields from when creating a new one. */
  template?: Host;
  defaults?: HostDialogProps["defaults"];
  onClose: () => void;
}) {
  const qc = useQueryClient();
  // The form changes neither the group nor the folder: dragging in the tree and "Move to group" do.
  const base = host ?? template;
  const groupId = base?.group ?? defaults?.groupId ?? 0;
  const nodeId = base ? base.node : (defaults?.nodeId ?? null);
  const [name, setName] = useState(base?.name ?? "");
  const [hostname, setHostname] = useState(base?.hostname ?? "");
  const [port, setPort] = useState(String(base?.port ?? 22));
  const [web, setWeb] = useState<WebLink[]>(base?.web.length ? base.web : [NEW_LINK]);
  const [notes, setNotes] = useState(host?.notes ?? "");
  const [production, setProduction] = useState(base?.production ?? false);
  // Reached through another of the user's hosts (a jump host), or directly.
  const [jumpHost, setJumpHost] = useState(base?.jump_host ? String(base.jump_host) : DIRECT);
  const [isJumpHost, setIsJumpHost] = useState(base?.is_jump_host ?? false);
  // Only the hosts marked for it, and the one already chosen.
  const jumpChoices = useAllHosts().filter(
    (h) => h.id !== host?.id && (h.isJumpHost || h.id === base?.jump_host),
  );

  const credentials = useCredentials().data ?? [];
  const [credentialChoice, setCredentialChoice] = useState<string>(
    base?.credential ? String(base.credential) : NEW_CREDENTIAL,
  );
  const creatingCredential = credentialChoice === NEW_CREDENTIAL;
  const [login, setLogin] = useState<LoginDraft>(EMPTY_LOGIN);
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string } | null>(null);

  const save = useMutation({
    mutationFn: async () => {
      let credential: number | null = creatingCredential ? null : Number(credentialChoice);
      if (creatingCredential && login.username) {
        try {
          const created = await inventoryApi.save("credentials", loginPayload(login));
          credential = created.id;
        } catch (e) {
          throw { scope: "credential", error: e };
        }
      }
      try {
        return await inventoryApi.save("hosts", {
          id: host?.id,
          group: groupId,
          node: nodeId,
          name,
          hostname,
          port: Number(port) || 22,
          credential,
          jump_host: jumpHost === DIRECT ? null : Number(jumpHost),
          is_jump_host: isJumpHost,
          // An address typed without a scheme is taken as https.
          web: web
            .map((l) => ({ ...l, url: l.url.trim() }))
            .filter((l) => l.url)
            .map((l) => (l.url.includes("://") ? l : { ...l, url: `https://${l.url}` })),
          // Only when edited, with the text it started from: the agent may have changed them since.
          ...(notes !== (host?.notes ?? "") && { notes, notes_was: host?.notes }),
          production,
        });
      } catch (e) {
        throw { scope: "host", error: e };
      }
    },
    onSuccess: () => {
      // The probe takes up to a second: asked again, but the dialog does not wait for it.
      void qc.invalidateQueries({ queryKey: ["host-status"] });
      return qc.invalidateQueries({ queryKey: ["inventory"] });
    },
  });
  const failure = save.error as { scope: "host" | "credential"; error: unknown } | null;
  const hostErrors = failure?.scope === "host" ? fieldErrors(failure.error) : {};
  const credErrors = failure?.scope === "credential" ? fieldErrors(failure.error) : {};

  const test = useMutation({
    mutationFn: () => {
      setTestResult(null);
      return inventoryApi.testConnection(host!.id);
    },
    onSuccess: (r) => setTestResult({ ok: r.ok, text: r.message }),
  });

  return (
    <FormDialog
      title={host ? `Edit ${host.name}` : template ? `Clone ${template.name}` : "New host"}
      onClose={onClose}
      pending={save.isPending}
      onSubmit={() => save.mutate(undefined, { onSuccess: onClose })}
      extraActions={
        host && (
          <div className="mr-auto flex min-w-0 items-center gap-2">
            <Button
              type="button"
              variant="ghost"
              disabled={test.isPending}
              onClick={() => test.mutate()}
              title="Tests the saved settings"
            >
              {test.isPending && <Loader2 className="animate-spin" />}
              Test connection
            </Button>
            {testResult && (
              <span
                role="status"
                title={testResult.text}
                className={cn(
                  "flex min-w-0 items-center gap-1 text-sm",
                  testResult.ok ? "text-green-600 dark:text-green-500" : "text-destructive",
                )}
              >
                {testResult.ok ? <Check className="size-3.5 shrink-0" /> : <X className="size-3.5 shrink-0" />}
                <span className="line-clamp-2 min-w-0 leading-4 break-words">{testResult.text}</span>
              </span>
            )}
          </div>
        )
      }
    >
      <Field id="host-name" label="Display name" error={hostErrors.name}>
        <Input
          id="host-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="web-01"
          required
          autoFocus
        />
      </Field>
      <div className="flex items-center gap-2">
        <Switch id="host-production" size="sm" checked={production} onCheckedChange={setProduction} />
        <Label htmlFor="host-production" className="font-normal">
          Production: the agent is told to be careful and ask before risky changes
        </Label>
      </div>
      <div className="grid grid-cols-[1fr_6rem] items-start gap-3">
        <Field id="host-hostname" label="Address" error={hostErrors.hostname}>
          <Input
            id="host-hostname"
            value={hostname}
            onChange={(e) => setHostname(e.target.value)}
            placeholder="10.0.0.12 or web-01.example.com"
            required
          />
        </Field>
        <Field id="host-port" label="Port" error={hostErrors.port}>
          <Input
            id="host-port"
            type="number"
            min={1}
            max={65535}
            value={port}
            onChange={(e) => setPort(e.target.value)}
          />
        </Field>
      </div>
      <WebLinks links={web} onChange={setWeb} error={hostErrors.web} />

      <fieldset className="grid gap-3 rounded-md border p-3">
        <legend className="px-1 text-sm font-medium">Access</legend>
        <Field
          id="host-cred"
          label="Login"
          error={hostErrors.credential}
          hint="Can be reused by any host. Stored encrypted, never shown to the agent."
        >
          <Select
            items={[
              { value: NEW_CREDENTIAL, label: "+ New login…" },
              ...credentials.map((c) => ({ value: String(c.id), label: loginLabel(c) })),
            ]}
            value={credentialChoice}
            onValueChange={(v) => setCredentialChoice(v ?? NEW_CREDENTIAL)}
          >
            <SelectTrigger id="host-cred" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent alignItemWithTrigger={false}>
              <SelectItem value={NEW_CREDENTIAL}>+ New login…</SelectItem>
              {credentials.map((c) => (
                <SelectItem key={c.id} value={String(c.id)}>
                  {loginLabel(c)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        {creatingCredential && (
          <>
            <LoginFields draft={login} onChange={setLogin} errors={credErrors} />
            {!login.username && (
              <p className="text-xs text-muted-foreground">
                Leave the username empty to save the host without access for now.
              </p>
            )}
          </>
        )}
        <FormError message={credErrors._} />
        <Field
          id="host-jump"
          label="Connect through"
          error={hostErrors.jump_host}
          hint={jumpChoices.length ? undefined : "No hosts are marked as jump hosts yet."}
        >
          <Select
            items={[
              { value: DIRECT, label: "Directly" },
              ...jumpChoices.map((h) => ({ value: String(h.id), label: h.name })),
            ]}
            value={jumpHost}
            onValueChange={(v) => setJumpHost(v ?? DIRECT)}
          >
            <SelectTrigger id="host-jump" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent alignItemWithTrigger={false}>
              <SelectItem value={DIRECT}>Directly</SelectItem>
              {jumpChoices.map((h) => (
                <SelectItem key={h.id} value={String(h.id)}>
                  {h.name}
                  <span className="text-muted-foreground">{h.path}</span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        <div className="flex items-center gap-2">
          <input
            id="host-is-jump"
            type="checkbox"
            className="size-4 accent-primary"
            checked={isJumpHost}
            onChange={(e) => setIsJumpHost(e.target.checked)}
          />
          <Label htmlFor="host-is-jump" className="font-normal">
            Jump host: other hosts can connect through this one
          </Label>
        </div>
      </fieldset>

      <Field
        id="host-notes"
        label="Notes"
        error={hostErrors.notes}
        hint="What runs on this host. The agent reads and updates this."
      >
        <Textarea
          id="host-notes"
          // Three lines whatever the text is long (it scrolls; the corner resizes it), not as
          // tall as the text: the agent's notes are long and would push the form down.
          className="field-sizing-fixed overflow-y-auto text-xs md:text-xs"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          rows={3}
        />
      </Field>
      <FormError message={hostErrors._} />
    </FormDialog>
  );
}

// --- Confirmation (delete, reset key…) ------------------------------------------------------

export function ConfirmDialog({
  title,
  description,
  confirmLabel,
  onConfirm,
  onClose,
}: {
  title: string;
  description: string;
  confirmLabel: string;
  onConfirm: () => Promise<unknown>;
  onClose: () => void;
}) {
  const remove = useInventoryMutation(onConfirm);
  const confirm = useRef<HTMLButtonElement>(null); // Enter confirms
  return (
    <Dialog disablePointerDismissal open onOpenChange={(open) => !open && onClose()}>
      <DialogContent showCloseButton={false} initialFocus={confirm}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {remove.isError && (
          <p role="alert" className="text-sm text-destructive">
            Action failed.
          </p>
        )}
        <DialogFooter>
          <DialogClose render={<Button variant="outline" />}>Cancel</DialogClose>
          <Button
            ref={confirm}
            variant="destructive"
            disabled={remove.isPending}
            onClick={() => remove.mutate(undefined, { onSuccess: onClose })}
          >
            {remove.isPending && <Loader2 className="animate-spin" />}
            {confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// --- SSH keys -------------------------------------------------------------------------------

/** Generate a new key pair on the server, or import an existing private key. */
export function SshKeyDialog({ onClose }: { onClose: () => void }) {
  const [mode, setMode] = useState<"generate" | "import">("generate");
  const [name, setName] = useState("");
  const [privateKey, setPrivateKey] = useState("");
  const [passphrase, setPassphrase] = useState("");
  const save = useInventoryMutation((data: Record<string, unknown>) =>
    inventoryApi.save("ssh-keys", data),
  );
  const errors = fieldErrors(save.error);

  return (
    <FormDialog
      title="New SSH key"
      description="The private key is stored encrypted on the backend and is never shown again."
      onClose={onClose}
      pending={save.isPending}
      submitLabel={mode === "generate" ? "Generate" : "Import"}
      onSubmit={() =>
        save.mutate(
          mode === "generate"
            ? { name }
            : { name, private_key: privateKey, passphrase },
          { onSuccess: onClose },
        )
      }
    >
      <Field id="key-name" label="Name" error={errors.name} hint="For example: laptop, ci, work.">
        <Input id="key-name" value={name} onChange={(e) => setName(e.target.value)} required autoFocus />
      </Field>
      <Field id="key-mode" label="Source">
        <Select
          items={KEY_MODES}
          value={mode}
          onValueChange={(v) => setMode(v as "generate" | "import")}
        >
          <SelectTrigger id="key-mode" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent alignItemWithTrigger={false}>
            {KEY_MODES.map((o) => (
              <SelectItem key={o.value} value={o.value}>
                {o.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>
      {mode === "import" && (
        <>
          <Field id="key-private" label="Private key" error={errors.private_key}>
            <Textarea
              id="key-private"
              value={privateKey}
              onChange={(e) => setPrivateKey(e.target.value)}
              rows={5}
              placeholder="-----BEGIN OPENSSH PRIVATE KEY-----"
              className="font-mono text-xs"
              spellCheck={false}
              required
            />
          </Field>
          <Field
            id="key-pass"
            label="Passphrase (if the key has one)"
            hint="Used once to decrypt the key; it is not stored."
          >
            <Input
              id="key-pass"
              type="password"
              value={passphrase}
              onChange={(e) => setPassphrase(e.target.value)}
              autoComplete="new-password"
            />
          </Field>
        </>
      )}
      <FormError message={errors._} />
    </FormDialog>
  );
}
