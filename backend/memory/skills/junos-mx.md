---
description: Juniper MX routers: what differs from EX/QFX, outage and lockout pitfalls (not checked on a real MX yet).
---

# Juniper MX routers (Junos)

Read `skill_junos-basics` first (how to type commands, the mandatory change procedure, the pauses).
NOTHING here is checked on a real MX: no MX config has been seen yet. You know the generic
syntax; before any change read the device's own `show configuration <area> | display set` and
follow its conventions. When you have worked on a real MX, write down what you verified (see the end).

## What differs from EX/QFX
- A router: interfaces are L3 by default, there is no access/trunk port model. VLANs are units
  with a `vlan-id` on a port with `vlan-tagging` / `flexible-vlan-tagging`; L2 is bridge-domains
  (or EVPN / VPLS) with `irb` as the gateway. Do not mix the two bridge styles on one interface.
- LAG members use `gigether-options 802.3ad aeN` (EX/QFX: `ether-options`); use what the
  existing config uses. Members on different FPCs are normal.
- Management is `fxp0` (out of band): never route production traffic over it.
- Dual routing engines: `commit synchronize` (or `system commit synchronize` in the config);
  check `show chassis routing-engine` before a change.

## Pitfalls
- Changing `vlan-tagging` or the encapsulation of a port resets all its units: an outage for
  everything on that port. Plan a window.
- eBGP without explicit import and export policies accepts and advertises more than you want:
  define both (reject by default) in the same commit as the neighbour. Before touching a live
  session look at `show bgp summary`, `show route receive-protocol bgp <peer>`,
  `show route advertising-protocol bgp <peer>`; try a policy with `test policy <name> <prefix>`.
- `clear bgp neighbor <peer> soft-inbound` is safe; a hard clear drops the session. Adding or
  removing a peer group or changing an AS number is an outage-class change.
- Moving an interface into a routing instance (VRF) changes its reachability at commit.
- The `lo0` filter governs everything to the routing engine (SSH, BGP, OSPF, SNMP): a missing
  term cuts the box off or drops the protocols. Read the existing filter, place terms with
  `insert ... before|after`, change it alone, and keep the term that accepts the operator's
  source network.
- Approval always: `request chassis routing-engine master switch`, FPC / PIC restarts, anything
  above.

## Checks after a change
`show interfaces terse | match "<if>|ae"`; `show lacp interfaces`; `show ospf neighbor`;
`show bgp summary`; `show chassis alarms`; `show log messages | last 30`. Leave the operator the
result: `show configuration <path> | display set`.
