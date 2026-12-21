---
description: Juniper EX/QFX switches: ELS check, port/VLAN/LAG pitfalls, lockout paths, free ports on QFX52xx, an example EX4300 deployment.
---

# Juniper EX / QFX switches (Junos)

Read `skill_junos-basics` first (how to type commands, the mandatory change procedure, the pauses).
You know the generic Junos syntax; this file holds only what is specific or easy to get wrong.
The device's own config always wins: read the relevant part (`show configuration <path> |
display set`) and copy its style and names before you write anything.

## ELS or not
`show configuration | display set | match "interface-mode|port-mode" | count` tells it apart.
- **ELS** (QFX5xxx / QFX10k, EX2300, EX3400, EX4300, EX4400, EX46xx; everything seen here):
  `interface-mode access|trunk`, `vlans X l3-interface irb.N`.
- **non-ELS** (old EX2200 / 3200 / 4200 / 4500 / 8200): `port-mode access|trunk`,
  `l3-interface vlan.N`, `interfaces vlan unit N`, `ethernet-switching-options`.

## Pitfalls
- VLANs are referred to by NAME in `vlan members`. The same id can carry a different name on
  another switch: check the local name first.
- `set ... vlan members X` ADDS to the list. An access port with two members fails the commit:
  `delete` the old member first. On a trunk, remove one VLAN with `delete ... vlan members X`;
  `delete ... vlan members` without a name removes them all.
- A native VLAN (`native-vlan-id N`) must also be in the trunk's members list.
- A port with no `vlan members` sits in the `default` VLAN (1).
- An explicit per-port statement overrides an `interface-range`.
- LAG: the L2/L3 config lives on `aeN`; a member keeps only `ether-options 802.3ad aeN`. A port
  that still has `unit 0 ...` cannot join a LAG until that is deleted. A new `aeN` needs
  `chassis aggregated-devices ethernet device-count` above N; lowering the count can drop LAGs.
- Dual-homing to two switches (MC-LAG, EVPN ESI-LAG) and virtual chassis changes (adding or
  renumbering members, `request virtual-chassis ...`) rename interfaces and may reload members:
  a design topic, plan it with the operator, do not improvise. `commit synchronize` on a VC.
- Management: EX `me0` (VC: `vme`), QFX `em0`; with `management-instance` the mgmt route lives in
  `routing-instances mgmt_junos`. In-band management through an `irb` rides a trunk: the `irb`,
  its VLAN and that trunk's members are the lockout path. Change them alone.
- A difference between two similar switches (RSTP on one and not on the other, a missing NTP or
  default route, `snmp community public`) is not yours to "fix" unasked: tell the operator.

## QFX52xx (fixed 100G boxes): find the free ports and mark them
Checked on a QFX5200-32C (Junos 23.4, ELS). Ports are `et-0/0/0..31`.

**Ports without a transceiver are invisible in `show` output**: missing from `show interfaces
terse` and `show interfaces descriptions`, and `show interfaces et-0/0/5 terse` answers `device
not found` even when the port is configured. Filtering `terse` gave 2 "empty" ports where there
were 28. Build the list from the config:
1. Full range from the hardware: `show chassis hardware`. PIC `32X40G/32X100G-QSFP` =
   `et-0/0/0..31` (breakout ports are `et-0/0/N:0..3`).
2. Configured ports: `show configuration interfaces | display set`. Every `et-0/0/N` that
   appears is configured, `interface-range` members too.
3. Free = full range minus configured.

**Free = no configuration at all for that port**; say in the answer that you used this
definition. Ports with configuration but no link, a description but no optic, or a trunk without
a description are NOT touched: list them for the operator.

**How a free port is marked depends on the device**: look at the ones already marked
(`show configuration interfaces | display set | match free`) and copy that. On this QFX it is only
`description --free--`; with none to copy, use just the description and tell the operator.

**Recipe**: one `set interfaces et-0/0/N description --free--` per port, through the change
procedure. Each new port is 3 diff lines under `[edit interfaces]`. Final check:
`show configuration interfaces | display set | match free | count` equals the expected number
(verify with the config: a description on a port without an optic does not show up in
`show interfaces descriptions`).

## Example deployment (anonymized, two real EX4300-48T, Junos 20.4R3-S3.4, ELS)
Names, ids and addresses are made up; the shapes are real. Two standalone switches (no virtual
chassis), `acc-1` and `acc-2`: `ge-0/0/0..47` copper and the SFP+ uplink module `xe-0/2/0..3`
(the config also carries unused `ge-0/2/N` stubs for the same cages: ignore them).
- **VLANs**: `Management`=7 (`l3-interface irb.7`), `Internet`=100, `Internal`=500,
  `Customer-A`=1000, `Customer-B`=1001, `Customer-A-colo`=1002, `Customer-C`=1004, and the
  built-in `default`=1. The Dell side (`skill_dell-os10`) knows only ids and descriptions.
- **Access port** (every user port):
```
set interfaces ge-0/0/6 description srv-11-eth3
set interfaces ge-0/0/6 unit 0 family ethernet-switching interface-mode access
set interfaces ge-0/0/6 unit 0 family ethernet-switching vlan members Internet
set interfaces ge-0/0/6 unit 0 family ethernet-switching storm-control default
```
  `storm-control default` is on EVERY port, free ones too: keep it on new ports. Descriptions:
  `<host>-<model>-<port>` (`-idrac` = BMC, on `Management`), `(COLO) <customer> <host> port 2`,
  `--free--`. Some older ports omit `interface-mode access` (the default); new ports include it.
- **Free port**: on one switch just `description --free--` (some with storm-control); on the
  other an interface-range `free` over `ge-0/0/0 to ge-0/0/47` with the description, plus per-port
  storm-control. To free a port: delete its `vlan` and `interface-mode`, set the description to
  `--free--`, keep storm-control.
- **Unused but planned port**: `set interfaces ge-0/0/7 disable`, description kept.
- **Rate limit** = a policer plus a filter in the ethernet-switching family:
```
set firewall policer 300M if-exceeding bandwidth-limit 300m
set firewall policer 300M if-exceeding burst-size-limit 2m
set firewall policer 300M then discard
set firewall family ethernet-switching filter 300M term limit_traffic then accept
set firewall family ethernet-switching filter 300M term limit_traffic then policer 300M
set interfaces ge-0/0/9 unit 0 family ethernet-switching filter input 300M       # output 300M too for a symmetric limit
set vlans Customer-A-colo forwarding-options filter input 300M                   # or a whole VLAN
```
  One switch has `200M`, `300M`, `400M` (burst 2m, 3m for 400M), the other `LIMIT-300M` /
  `POLICER-LIMIT-300M` (burst 1m). Reuse an existing one (`show configuration firewall |
  display set`) instead of creating a duplicate.
- **Trunk to a server**: `native-vlan-id 100`, `interface-mode trunk`,
  `vlan members [ Internet Customer-C ]`, `filter input/output LIMIT-300M`, storm-control.
- **Uplink to the Dell VLT pair**: one LAG `ae0`, member `xe-0/2/0` to `core-a` p47 and
  `xe-0/2/1` to `core-b` p47 (the dual-homed side of a VLT port-channel): `ether-options 802.3ad
  ae0` on the members; on `ae0` `minimum-links 1`, `lacp active`, `lacp periodic slow`,
  `interface-mode trunk`, `vlan members [ Management Internet ... ]`.
  A VLAN reaches the switch only if it is in BOTH the Junos `ae0` members and the Dell
  port-channel `allowed vlan` list on both VLT peers: adding a VLAN is a three-device change.
- **Management**: `irb.7` (10.0.7.0/24) is the only L3 interface, `set snmp interface irb.7`.
  The Management VLAN rides `ae0`: a mistake in the `ae0` members or `irb.7` is a lockout.
- **System**: `lldp` and `lldp-med` on `all`, `igmp-snooping vlan default`. RSTP is configured
  on one switch and not on the other (without it loops are not blocked).

## Checks after a change
`show interfaces terse | match "<port>|ae|irb"`; `show ethernet-switching interface <port>`
(which VLANs the port carries, STP state); `show vlans <name>`; `show lacp interfaces`;
`show log messages | last 30`. Leave the operator the result:
`show configuration <path> | display set`.
