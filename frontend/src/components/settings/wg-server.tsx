"use client";

import { Download, Laptop, Pencil, Plus, RefreshCw, Server, Trash2 } from "lucide-react";
import { useState } from "react";

import { ConfirmDialog, Field, FormDialog, FormError } from "@/components/inventory/dialogs";
import { VpnAlerts } from "@/components/settings/vpn-alerts";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  CodeBlock,
  CodeBlockActions,
  CodeBlockContent,
  CodeBlockCopyButton,
} from "@/components/ui/code-block";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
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
import { fieldErrors } from "@/lib/inventory";
import {
  type Peer,
  type PeerStatus,
  type TunnelState,
  type VpnServer as ServerInfo,
  formatAgo,
  formatBytes,
  installCommands,
  useDeletePeer,
  usePeers,
  useRotatePeer,
  useSavePeer,
  useSaveVpnServer,
  useVpnServer,
  useVpnStatus,
} from "@/lib/vpn";

type BadgeVariant = "default" | "secondary" | "destructive" | "outline";

const SERVER_STATE: Record<TunnelState, { label: string; variant: BadgeVariant }> = {
  up: { label: "Listening", variant: "default" },
  down: { label: "Down", variant: "destructive" },
  pending: { label: "Starting", variant: "secondary" },
  error: { label: "Error", variant: "destructive" },
  disabled: { label: "Off", variant: "outline" },
  unknown: { label: "Unknown", variant: "outline" },
};

const PEER_STATE: Record<TunnelState, { label: string; variant: BadgeVariant }> = {
  up: { label: "Connected", variant: "default" },
  down: { label: "Not connected", variant: "secondary" },
  pending: { label: "Waiting for the server", variant: "outline" },
  error: { label: "Error", variant: "destructive" },
  disabled: { label: "Off", variant: "outline" },
  unknown: { label: "Unknown", variant: "outline" },
};

/** ShellPair as a WireGuard server: peers (remote hosts, your own devices) connect to it. */
export function WgServerSection() {
  const status = useVpnStatus().data;
  const server = useVpnServer();
  const peers = usePeers();
  const saveServer = useSaveVpnServer();
  const savePeer = useSavePeer();
  const removePeer = useDeletePeer();
  const rotate = useRotatePeer();
  const [editingServer, setEditingServer] = useState(false);
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<Peer | null>(null);
  const [rotating, setRotating] = useState<Peer | null>(null);
  /** A peer fresh from a create or a rotate: its configuration is on screen, once. */
  const [issued, setIssued] = useState<Peer | null>(null);
  const byId = new Map(status?.peers.map((p) => [p.id, p]));
  const info = server.data;
  const state: TunnelState | undefined = info && !info.enabled ? "disabled" : status?.server?.state;

  return (
    <section className="grid gap-3" aria-labelledby="wg-server-title">
      <div className="grid gap-2">
        <div className="flex min-h-7 items-center gap-3">
          <h2 id="wg-server-title" className="flex-1 font-medium">
            WireGuard server
          </h2>
          {info && (
            <Button size="sm" onClick={() => setAdding(true)}>
              <Plus /> Add peer
            </Button>
          )}
        </div>
        <p className="text-sm text-muted-foreground">
          ShellPair runs a WireGuard server and other machines connect to it. Use it when ShellPair has
          a public address, for example on a cloud VM: a remote server connects to ShellPair
          itself, so it can sit behind NAT with no address of its own, and ShellPair manages it
          through the VPN.
        </p>
        <ol className="list-decimal space-y-0.5 pl-5 text-sm text-muted-foreground">
          <li>Set up the server: the address this ShellPair is reached at, and a port.</li>
          <li>Add a peer for each machine and install the configuration you get on it.</li>
          <li>Add the machine to Hosts with the VPN address shown on its peer.</li>
        </ol>
        <p className="text-sm text-muted-foreground">
          A peer cannot connect to anything: only ShellPair connects to it, and peers do not see
          each other. The one exception is a peer marked &quot;Can open ShellPair&quot;, for your
          own laptop: it may open this interface through the VPN.
        </p>
      </div>

      <VpnAlerts status={status} />
      {server.isError && <p className="text-sm text-destructive">Failed to load the server.</p>}
      {server.isSuccess && !info && (
        <Empty className="border border-dashed">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <Server />
            </EmptyMedia>
            <EmptyTitle>The server is not set up</EmptyTitle>
            <EmptyDescription>Nothing connects to ShellPair until you set it up.</EmptyDescription>
          </EmptyHeader>
          <EmptyContent>
            <Button size="sm" onClick={() => setEditingServer(true)}>
              Set up the server
            </Button>
          </EmptyContent>
        </Empty>
      )}

      {info && (
        <Item variant="muted">
          <ItemMedia variant="icon">
            <Server />
          </ItemMedia>
          <ItemContent>
            <ItemTitle>
              {info.endpoint}
              {state && <Badge variant={SERVER_STATE[state].variant}>{SERVER_STATE[state].label}</Badge>}
            </ItemTitle>
            <ItemDescription className="font-mono text-xs">
              {info.subnet} · ShellPair is {info.address}
            </ItemDescription>
            {state === "error" && status?.server?.error && (
              <p className="text-xs break-words text-destructive">{status.server.error}</p>
            )}
          </ItemContent>
          <ItemActions>
            <Switch
              size="sm"
              aria-label="Server enabled"
              checked={info.enabled}
              disabled={saveServer.isPending}
              onCheckedChange={(enabled) => saveServer.mutate({ enabled })}
            />
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="Edit the server"
              title="Edit"
              onClick={() => setEditingServer(true)}
            >
              <Pencil />
            </Button>
          </ItemActions>
        </Item>
      )}

      <ItemGroup className="gap-2">
        {peers.data?.map((peer) => (
          <PeerItem
            key={peer.id}
            peer={peer}
            status={byId.get(peer.id)}
            busy={savePeer.isPending}
            onToggle={(enabled) => savePeer.mutate({ id: peer.id, enabled })}
            onRotate={() => setRotating(peer)}
            onDelete={() => setDeleting(peer)}
          />
        ))}
      </ItemGroup>

      {editingServer && <ServerDialog server={info ?? undefined} onClose={() => setEditingServer(false)} />}
      {adding && <PeerDialog onCreated={setIssued} onClose={() => setAdding(false)} />}
      {issued?.config && info && (
        <PeerConfigDialog
          peer={issued}
          config={issued.config}
          serverAddress={info.address}
          onClose={() => setIssued(null)}
        />
      )}
      {rotating && (
        <ConfirmDialog
          title={`New keys for ${rotating.name}?`}
          description="Its current configuration stops working at once. You get a new one to install."
          confirmLabel="Replace the keys"
          onConfirm={async () => setIssued(await rotate.mutateAsync(rotating.id))}
          onClose={() => setRotating(null)}
        />
      )}
      {deleting && (
        <ConfirmDialog
          title={`Delete the peer ${deleting.name}?`}
          description="It can no longer connect, and its address is free for the next peer."
          confirmLabel="Delete"
          onConfirm={() => removePeer.mutateAsync(deleting.id)}
          onClose={() => setDeleting(null)}
        />
      )}
    </section>
  );
}

function PeerItem({
  peer,
  status,
  busy,
  onToggle,
  onRotate,
  onDelete,
}: {
  peer: Peer;
  status?: PeerStatus;
  busy: boolean;
  onToggle: (enabled: boolean) => void;
  onRotate: () => void;
  onDelete: () => void;
}) {
  const state: TunnelState | undefined = !peer.enabled ? "disabled" : status?.state;
  return (
    <Item variant="outline">
      <ItemMedia variant="icon">
        <Laptop />
      </ItemMedia>
      <ItemContent>
        <ItemTitle>
          {peer.name}
          {state && <Badge variant={PEER_STATE[state].variant}>{PEER_STATE[state].label}</Badge>}
          {peer.ui_access && <Badge variant="outline">can open ShellPair</Badge>}
        </ItemTitle>
        <ItemDescription className="font-mono text-xs">{peer.address}</ItemDescription>
        {state === "up" && status?.latest_handshake && (
          <p className="text-xs text-muted-foreground">
            From {status.remote} · handshake {formatAgo(status.latest_handshake)} · received{" "}
            {formatBytes(status.rx)} · sent {formatBytes(status.tx)}
          </p>
        )}
        {state === "down" && status?.latest_handshake && (
          <p className="text-xs text-muted-foreground">Last seen {formatAgo(status.latest_handshake)}.</p>
        )}
      </ItemContent>
      <ItemActions>
        <Switch
          size="sm"
          aria-label={`${peer.name} enabled`}
          checked={peer.enabled}
          disabled={busy}
          onCheckedChange={onToggle}
        />
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={`New keys for ${peer.name}`}
          title="New keys and configuration"
          onClick={onRotate}
        >
          <RefreshCw />
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={`Delete ${peer.name}`}
          title="Delete"
          onClick={onDelete}
        >
          <Trash2 />
        </Button>
      </ItemActions>
    </Item>
  );
}

function ServerDialog({ server, onClose }: { server?: ServerInfo; onClose: () => void }) {
  const save = useSaveVpnServer();
  const [host, setHost] = useState(server?.host ?? "");
  const [port, setPort] = useState(String(server?.port ?? 51820));
  const [subnet, setSubnet] = useState(server?.subnet ?? "10.88.0.0/24");
  const errors = fieldErrors(save.error);
  const hasPeers = (server?.peer_count ?? 0) > 0;

  return (
    <FormDialog
      title={server ? "Edit the server" : "Set up the server"}
      onClose={onClose}
      pending={save.isPending}
      submitLabel={server ? "Save" : "Set up"}
      onSubmit={() =>
        save.mutate(
          { host: host.trim(), port: Number(port), ...(hasPeers ? {} : { subnet: subnet.trim() }) },
          { onSuccess: onClose },
        )
      }
    >
      <Field id="vpn-server-host" label="Public address" error={errors.host} hint="The name or IP peers reach this ShellPair at.">
        <Input
          id="vpn-server-host"
          value={host}
          className="font-mono"
          placeholder="shellpair.example.com"
          required
          onChange={(e) => setHost(e.target.value)}
        />
      </Field>
      <Field
        id="vpn-server-port"
        label="UDP port"
        error={errors.port}
        hint="docker-compose publishes 51820–51829 (SHELLPAIR_WG_PORTS)."
      >
        <Input
          id="vpn-server-port"
          type="number"
          min={1}
          max={65535}
          value={port}
          className="font-mono"
          required
          onChange={(e) => setPort(e.target.value)}
        />
      </Field>
      <Field
        id="vpn-server-subnet"
        label="VPN subnet"
        error={errors.subnet}
        hint={hasPeers ? "Fixed while peers have addresses in it." : "Addresses inside the VPN."}
      >
        <Input
          id="vpn-server-subnet"
          value={subnet}
          className="font-mono"
          disabled={hasPeers}
          onChange={(e) => setSubnet(e.target.value)}
        />
      </Field>
      <FormError message={errors._} />
    </FormDialog>
  );
}

function PeerDialog({ onCreated, onClose }: { onCreated: (peer: Peer) => void; onClose: () => void }) {
  const save = useSavePeer();
  const [name, setName] = useState("");
  const [uiAccess, setUiAccess] = useState(false);
  const errors = fieldErrors(save.error);

  return (
    <FormDialog
      title="Add peer"
      description="You get its WireGuard configuration, with keys and a preshared key, once."
      onClose={onClose}
      pending={save.isPending}
      submitLabel="Add"
      onSubmit={() =>
        save.mutate(
          { name: name.trim(), ui_access: uiAccess },
          {
            onSuccess: (peer) => {
              onCreated(peer);
              onClose();
            },
          },
        )
      }
    >
      <Field id="vpn-peer-name" label="Name" error={errors.name}>
        <Input
          id="vpn-peer-name"
          value={name}
          maxLength={100}
          placeholder="my-laptop"
          autoFocus
          required
          onChange={(e) => setName(e.target.value)}
        />
      </Field>
      <div className="flex items-start gap-2">
        <Checkbox
          id="vpn-peer-ui"
          className="mt-0.5"
          checked={uiAccess}
          onCheckedChange={(checked) => setUiAccess(checked === true)}
        />
        <div className="grid gap-1">
          <Label htmlFor="vpn-peer-ui" className="font-normal">
            Can open ShellPair
          </Label>
          <p className="text-xs text-muted-foreground">
            For your own devices. Without it the peer cannot connect to anything: only ShellPair
            connects to it.
          </p>
        </div>
      </div>
      <FormError message={errors._} />
    </FormDialog>
  );
}

function PeerConfigDialog({
  peer,
  config,
  serverAddress,
  onClose,
}: {
  peer: Peer;
  config: string;
  serverAddress: string;
  onClose: () => void;
}) {
  const download = () => {
    const url = URL.createObjectURL(new Blob([config], { type: "text/plain" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "shellpair.conf";
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <Dialog disablePointerDismissal open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Configuration of {peer.name}</DialogTitle>
          <DialogDescription>
            Its address inside the VPN is {peer.address}.
            {peer.ui_access && (
              <>
                {" "}
                Once connected, ShellPair opens at{" "}
                <span className="font-mono">http://{serverAddress}:3000</span>.
              </>
            )}
          </DialogDescription>
        </DialogHeader>
        <Alert>
          <AlertTitle>Shown once</AlertTitle>
          <AlertDescription>
            ShellPair does not keep this private key. If the configuration is lost, replace the
            peer&apos;s keys and install the new one.
          </AlertDescription>
        </Alert>
        <div className="grid min-w-0 gap-1.5">
          <span className="text-sm font-medium">WireGuard configuration</span>
          <CodeBlock size="sm">
            <CodeBlockActions>
              <CodeBlockCopyButton value={config} />
            </CodeBlockActions>
            <CodeBlockContent className="max-h-56">{config}</CodeBlockContent>
          </CodeBlock>
        </div>
        <div className="grid min-w-0 gap-1.5">
          <span className="text-sm font-medium">Or run this on a Linux host</span>
          <CodeBlock size="sm">
            <CodeBlockActions>
              <CodeBlockCopyButton value={installCommands(config)} />
            </CodeBlockActions>
            <CodeBlockContent className="max-h-40">{installCommands(config)}</CodeBlockContent>
          </CodeBlock>
        </div>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={download}>
            <Download /> Download shellpair.conf
          </Button>
          <Button type="button" onClick={onClose}>
            Done
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
