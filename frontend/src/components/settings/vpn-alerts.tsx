"use client";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import type { VpnStatus } from "@/lib/vpn";

/** Why WireGuard does not work at all right now; shown on top of both WireGuard sections. */
export function VpnAlerts({ status }: { status?: VpnStatus }) {
  const agent = status?.agent;
  if (!agent) return null;
  if (!agent.online) {
    return (
      <Alert variant="destructive">
        <AlertTitle>The WireGuard service is not running</AlertTitle>
        <AlertDescription>
          What you set up here is saved but not applied. Start the <code>wg</code> service
          (<code>docker compose up -d wg</code>).
        </AlertDescription>
      </Alert>
    );
  }
  if (agent.error) {
    return (
      <Alert variant="destructive">
        <AlertTitle>WireGuard does not work on this machine</AlertTitle>
        <AlertDescription className="break-words">{agent.error}</AlertDescription>
      </Alert>
    );
  }
  if (agent.firewall_error) {
    return (
      <Alert variant="destructive">
        <AlertTitle>The VPN firewall could not be loaded</AlertTitle>
        <AlertDescription className="break-words">
          Without it the other side of a connection could open ShellPair&apos;s own ports, so every
          connection is kept down. {agent.firewall_error}
        </AlertDescription>
      </Alert>
    );
  }
  return null;
}
