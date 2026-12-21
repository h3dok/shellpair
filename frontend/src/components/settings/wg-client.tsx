"use client";

import { Network, Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";

import { ConfirmDialog, Field, FormDialog, FormError } from "@/components/inventory/dialogs";
import { VpnAlerts } from "@/components/settings/vpn-alerts";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import {
  Item,
  ItemActions,
  ItemContent,
  ItemDescription,
  ItemGroup,
  ItemMedia,
  ItemTitle,
} from "@/components/ui/item";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { fieldErrors } from "@/lib/inventory";
import { describeError } from "@/lib/mcp";
import {
  type Tunnel,
  type TunnelState,
  type TunnelStatus,
  formatAgo,
  formatBytes,
  useDeleteTunnel,
  useSaveTunnel,
  useTunnelConfig,
  useTunnels,
  useVpnStatus,
} from "@/lib/vpn";

const STATE: Record<TunnelState, { label: string; variant: "default" | "secondary" | "destructive" | "outline" }> = {
  up: { label: "Connected", variant: "default" },
  down: { label: "No answer", variant: "destructive" },
  pending: { label: "Starting", variant: "secondary" },
  error: { label: "Error", variant: "destructive" },
  disabled: { label: "Off", variant: "outline" },
  unknown: { label: "Unknown", variant: "outline" },
};

/** ShellPair as a WireGuard client: connections to servers elsewhere, to reach networks behind them. */
export function WgClientSection() {
  const tunnels = useTunnels();
  const status = useVpnStatus();
  const save = useSaveTunnel();
  const remove = useDeleteTunnel();
  const [editing, setEditing] = useState<Tunnel | "new" | null>(null);
  const [deleting, setDeleting] = useState<Tunnel | null>(null);
  const [ignored, setIgnored] = useState<string[]>([]);
  const byId = new Map(status.data?.tunnels.map((t) => [t.id, t]));

  return (
    <section className="grid gap-3" aria-labelledby="wg-client-title">
      <div className="grid gap-2">
        <div className="flex items-center gap-3">
          <h2 id="wg-client-title" className="flex-1 font-medium">
            WireGuard client
          </h2>
          <Button size="sm" onClick={() => setEditing("new")}>
            <Plus /> Add connection
          </Button>
        </div>
        <p className="text-sm text-muted-foreground">
          ShellPair connects to a WireGuard server that runs somewhere else and gets access to the
          networks behind it. Use it to manage devices in a network ShellPair is not part of: the
          switches and servers of an office behind its router, a private network in a cloud.
          ShellPair itself needs no public address for this.
        </p>
        <ol className="list-decimal space-y-0.5 pl-5 text-sm text-muted-foreground">
          <li>On that WireGuard server, create a client (peer) for ShellPair.</li>
          <li>
            Add a connection here and paste the client configuration. Its{" "}
            <span className="font-mono">AllowedIPs</span> are the networks ShellPair will reach.
          </li>
          <li>Add the devices to Hosts with the addresses they have in that network.</li>
        </ol>
      </div>

      <VpnAlerts status={status.data} />
      {tunnels.isError && (
        <Alert variant="destructive">
          <AlertTitle>Could not load the connections</AlertTitle>
          <AlertDescription className="grid justify-items-start gap-2">
            {describeError(tunnels.error)}
            <Button size="xs" variant="outline" onClick={() => tunnels.refetch()}>
              Try again
            </Button>
          </AlertDescription>
        </Alert>
      )}
      {save.isError && !editing && (
        <Alert variant="destructive">
          <AlertTitle>Could not save the connection</AlertTitle>
          <AlertDescription>{fieldErrors(save.error)._ ?? describeError(save.error)}</AlertDescription>
        </Alert>
      )}
      {ignored.length > 0 && (
        <Alert>
          <AlertTitle>IPv6 entries were left out</AlertTitle>
          <AlertDescription className="grid justify-items-start gap-2">
            <span>
              Only IPv4 works inside the VPN for now, so{" "}
              <span className="font-mono">{ignored.join(", ")}</span> from the file is not used.
            </span>
            <Button size="xs" variant="outline" onClick={() => setIgnored([])}>
              OK
            </Button>
          </AlertDescription>
        </Alert>
      )}

      {tunnels.isPending && <p className="text-sm text-muted-foreground">Loading…</p>}
      {tunnels.data?.length === 0 && (
        <Empty className="border border-dashed">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <Network />
            </EmptyMedia>
            <EmptyTitle>No connections yet</EmptyTitle>
            <EmptyDescription>
              Create a client for ShellPair on your WireGuard server and paste its configuration here.
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      )}
      <ItemGroup className="gap-2">
        {tunnels.data?.map((tunnel) => (
          <TunnelItem
            key={tunnel.id}
            tunnel={tunnel}
            status={byId.get(tunnel.id)}
            busy={save.isPending}
            onToggle={(enabled) => save.mutate({ id: tunnel.id, enabled })}
            onEdit={() => setEditing(tunnel)}
            onDelete={() => setDeleting(tunnel)}
          />
        ))}
      </ItemGroup>

      {editing && (
        <TunnelDialog
          tunnel={editing === "new" ? undefined : editing}
          onSaved={(saved) => setIgnored(saved.ignored)}
          onClose={() => setEditing(null)}
        />
      )}
      {deleting && (
        <ConfirmDialog
          title={`Delete the connection ${deleting.name}?`}
          description="Hosts behind it stay in the inventory but cannot be reached until you connect them another way. The WireGuard server is not touched."
          confirmLabel="Delete"
          onConfirm={() => remove.mutateAsync(deleting.id)}
          onClose={() => setDeleting(null)}
        />
      )}
    </section>
  );
}

function TunnelItem({
  tunnel,
  status,
  busy,
  onToggle,
  onEdit,
  onDelete,
}: {
  tunnel: Tunnel;
  status?: TunnelStatus;
  busy: boolean;
  onToggle: (enabled: boolean) => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  // The list is fresher than the polled status right after a switch.
  const state: TunnelState | undefined = !tunnel.enabled ? "disabled" : status?.state;
  const shown = state === "disabled" && status?.state !== "disabled" ? undefined : status;
  return (
    <Item variant="outline">
      <ItemMedia variant="icon">
        <Network />
      </ItemMedia>
      <ItemContent>
        <ItemTitle>
          {tunnel.name}
          {state && <Badge variant={STATE[state].variant}>{STATE[state].label}</Badge>}
          {tunnel.has_preshared_key && <Badge variant="outline">preshared key</Badge>}
        </ItemTitle>
        <ItemDescription className="font-mono text-xs">
          {tunnel.endpoint} → {tunnel.allowed_ips.join(", ")}
        </ItemDescription>
        {state === "error" && status?.error && (
          <p className="text-xs break-words text-destructive">{status.error}</p>
        )}
        {state === "down" && (
          <p className="text-xs text-muted-foreground">
            {status?.latest_handshake
              ? `The server stopped answering; last handshake ${formatAgo(status.latest_handshake)}.`
              : "The server has never answered: check its address, and that it has ShellPair as a client."}
          </p>
        )}
        {state === "up" && shown?.latest_handshake && (
          <p className="text-xs text-muted-foreground">
            Handshake {formatAgo(shown.latest_handshake)} · received {formatBytes(shown.rx)} · sent{" "}
            {formatBytes(shown.tx)}
          </p>
        )}
      </ItemContent>
      <ItemActions>
        <Switch
          size="sm"
          aria-label={`${tunnel.name} enabled`}
          checked={tunnel.enabled}
          disabled={busy}
          onCheckedChange={onToggle}
        />
        <Button size="icon-sm" variant="ghost" aria-label={`Edit ${tunnel.name}`} title="Edit" onClick={onEdit}>
          <Pencil />
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={`Delete ${tunnel.name}`}
          title="Delete"
          onClick={onDelete}
        >
          <Trash2 />
        </Button>
      </ItemActions>
    </Item>
  );
}

function TunnelDialog({
  tunnel,
  onSaved,
  onClose,
}: {
  tunnel?: Tunnel;
  onSaved: (tunnel: Tunnel) => void;
  onClose: () => void;
}) {
  // An existing connection is edited as the file it is: load it, keys and all, then show it.
  const stored = useTunnelConfig(tunnel?.id);
  if (tunnel && !stored.data) {
    return (
      <Dialog disablePointerDismissal open onOpenChange={(open) => !open && onClose()}>
        <DialogContent className="sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Edit {tunnel.name}</DialogTitle>
            <DialogDescription>
              {stored.isError ? "The configuration could not be loaded." : "Loading the configuration…"}
            </DialogDescription>
          </DialogHeader>
        </DialogContent>
      </Dialog>
    );
  }
  return (
    <TunnelForm tunnel={tunnel} initialConfig={stored.data?.config ?? ""} onSaved={onSaved} onClose={onClose} />
  );
}

function TunnelForm({
  tunnel,
  initialConfig,
  onSaved,
  onClose,
}: {
  tunnel?: Tunnel;
  initialConfig: string;
  onSaved: (tunnel: Tunnel) => void;
  onClose: () => void;
}) {
  const save = useSaveTunnel();
  const [name, setName] = useState(tunnel?.name ?? "");
  const [config, setConfig] = useState(initialConfig);
  const errors = fieldErrors(save.error);

  return (
    <FormDialog
      title={tunnel ? `Edit ${tunnel.name}` : "Add connection"}
      description="ShellPair connects as a client. The configuration is stored encrypted."
      wide
      onClose={onClose}
      pending={save.isPending}
      submitLabel={tunnel ? "Save" : "Add"}
      onSubmit={() =>
        save.mutate(
          { id: tunnel?.id, name: name.trim(), config },
          {
            onSuccess: (saved) => {
              onSaved(saved);
              onClose();
            },
          },
        )
      }
    >
      <Field id="vpn-name" label="Name" error={errors.name}>
        <Input
          id="vpn-name"
          value={name}
          maxLength={100}
          placeholder="Office"
          required
          onChange={(e) => setName(e.target.value)}
        />
      </Field>
      <Field
        id="vpn-config"
        label="Configuration"
        error={errors.config}
        hint={
          tunnel
            ? "Change what you need and save: the connection is set up again from this text."
            : "The client .conf from your WireGuard server. AllowedIPs are the networks ShellPair reaches through it."
        }
      >
        <Textarea
          id="vpn-config"
          value={config}
          rows={14}
          spellCheck={false}
          autoComplete="off"
          className="max-h-[50dvh] font-mono text-sm"
          placeholder={"[Interface]\nPrivateKey = …\nAddress = 10.8.0.2/32\n\n[Peer]\nPublicKey = …\nPresharedKey = …\nEndpoint = vpn.example.com:51820\nAllowedIPs = 192.168.1.0/24"}
          required
          onChange={(e) => setConfig(e.target.value)}
        />
      </Field>
      <FormError message={errors._} />
    </FormDialog>
  );
}
