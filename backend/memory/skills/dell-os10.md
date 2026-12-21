---
description: Dell SmartFabric OS10 switches: changes apply at once, write memory, VLAN/trunk/LAG/VLT/STP, RoCEv2 (PFC/ETS/DCBX), an example VLT pair.
---

# Dell PowerSwitch with SmartFabric OS10

Checked against real configs of a VLT pair (here `core-a` / `core-b`, OS10 10.4.3.11); the names,
VLANs and addresses in the examples are made up. Lines marked (verify) are still from vendor
knowledge only. OS10 is a Cisco-like CLI on Linux. Compare
with Junos (`skill_junos-basics`): the model here is the opposite.
- A saved `show running-configuration` starts with a banner line `WARNING: Cluster manager is
  still using default credentials` followed by `! Version ...`: that is output noise, not config.
- Never copy `username`/`system-user` lines or hashes from any saved config into a new one.

## The core principle: every line applies immediately
- `configure terminal` puts you in config mode and EACH command takes effect on the
  **running** configuration the moment you press Enter. There is no candidate, no commit, no
  diff, no automatic rollback.
- Running config is lost on reload; **startup** config is what survives. Persist with
  `write memory` (same as `copy running-configuration startup-configuration`).
  So the unsaved running config is itself the safety net: if a change locks the operator out,
  a reload (power cycle) returns to the last saved state. Therefore:
  - do NOT `write memory` until the change is verified and management access still works;
  - `write memory` also saves anything someone else changed earlier: check `show running-configuration`
    vs `show startup-configuration` differences you did not make before saving (`show diff`-style
    comparison is not built in; compare the relevant sections by eye) and ask if unsure.
- Remove a setting with `no <the same command>` (`no switchport trunk allowed vlan 300`).
  Prepare the exact undo commands before you start; there is no `rollback`.
- Optional transaction mode (`start transaction` ... `commit`/`abort`) exists on newer 10.x
  releases (verify with `?` in config mode); do not rely on it unless the operator confirms.
- Backup before changing: `copy running-configuration config://pre-<ticket>.cfg`
  (listed by `dir config`); restoring with `copy config://pre-<ticket>.cfg running-configuration`
  MERGES, it does not replace, so it is not a clean rollback.

## Operating mode: check first
- `show switch-operating-mode`. **Full Switch** = normal CLI configuration (this text).
  **SmartFabric** (SFS) = the fabric is managed by SmartFabric Services / OpenManage Network
  Integration and most L2/L3 CLI is blocked or overwritten: do not configure interfaces/VLANs
  by hand, tell the operator. Leaving SmartFabric mode is destructive: approval.
- `show version`, `show system`, `show inventory` for model/release; syntax differs by release.
- On 10.4.3.11 (the example deployment) a default/unused port is an L2 access port in VLAN 1
  (`switchport access vlan 1`, `no shutdown`), and `interface vlan1` is `shutdown`. A routed port
  or a LAG member shows `no switchport`. Defaults differ by release: look at an existing port
  first (`show running-configuration interface ethernet 1/1/1`) and always set the mode explicitly.

## Running commands through `run_command`
Probe once per host and record the recipe that works in the host notes.
- You type into the operator's interactive CLI session, and its mode persists between calls. After `configure terminal` (and `interface ...`) the next calls
  stay in that mode until `end`. One CLI command per line, several lines per call: the platform
  types them one by one and stops at a line the device refuses (not checked on OS10 yet, verify).
  Show commands inside config mode need `do` (`do show vlan`).
- From a Linux shell (`linuxadmin`, bash): `clish -c "show version | no-more"`.
- If that does not work, write the exact lines for the operator to paste and verify with
  `read_terminal` + show commands. Never guess a half-applied state.
- Always `| no-more`. Filters: `| grep <text>`, `| except <text>`, `| find <text>`.
- Config applies line by line, so a failing line does NOT stop the next ones. Read the whole
  output, apply risky changes one step at a time, and verify.
- Go easy on the device (your rules): after a block of config lines and after
  `write memory` call `wait` for 3-5 s before the next command; never parallel calls to one
  switch; `wait` 10-30 s between checks of a state (LACP, VLT) instead of polling.

## Naming
- The saved config prints names without a space: `ethernet1/1/5`, `port-channel10`, `vlan100`,
  `mgmt1/1/1`; the CLI accepts both `interface ethernet 1/1/5` and `interface ethernet1/1/5`.
  Chassis/slot/port; breakout `ethernet 1/1/N:M`; loopback `loopback N`.
- Ranges: `interface range ethernet 1/1/1-1/1/12` (note: `ethernet1/1/53-1/1/54` in VLT).
- Breakout is a GLOBAL command on this model (the 100G ports are mapped as single 100G):
  `interface breakout 1/1/49 map 100g-1x` (other maps `25g-4x`, `10g-4x`, `40g-1x` depending on
  the port). Changing it recreates the ports (their config is lost, links flap): approval, plan.
- `allow unsupported-transceiver` is set globally here (third-party optics are OK).

## VLANs and ports (L2)
```
interface vlan 100
 description USERS
 no shutdown
!
interface vlan 200
 description VOICE
!
interface ethernet 1/1/5
 description pc-ivanov
 no shutdown
 switchport mode access
 switchport access vlan 100
!
interface ethernet 1/1/48
 description uplink-core
 no shutdown
 switchport mode trunk
 switchport access vlan 99                  # in trunk mode this is the UNTAGGED/native VLAN
 switchport trunk allowed vlan 100,200,300-310
```
- A VLAN exists only after `interface vlan N`; `show vlan` lists it with member ports.
- Native/untagged VLAN on a trunk = `switchport access vlan N`, tagged VLANs =
  `switchport trunk allowed vlan ...` (a common point of confusion; do not look for `native vlan`).
- Add/remove a VLAN on a trunk: `switchport trunk allowed vlan 400` adds, `no switchport trunk
  allowed vlan 400` removes (additive, unlike a list replacement) (verify on your release).
- Range: `interface range ethernet 1/1/1-1/1/24` then the same lines.
- Port to a different mode: set the new mode and VLANs, then `no` the stale lines; check with
  `show running-configuration interface ethernet 1/1/5`.

## L3 gateway for a VLAN (SVI) and routed ports
```
interface vlan 100
 ip address 10.0.100.2/24
 no shutdown
!
interface ethernet 1/1/47
 no switchport
 ip address 10.0.0.1/31
 no shutdown
!
ip route 0.0.0.0/0 10.0.0.0
```
VRRP gateway on a VLAN (virtual 10.0.100.1):
```
interface vlan 100
 ip address 10.0.100.2/24
 vrrp-group 100
  virtual-address 10.0.100.1
  priority 200
```
(VRRPv3 may need `vrrp version 3`; on a VLT pair prefer VLT peer-routing/active-active VRRP,
see below) (verify). OSPF: `router ospf 1` / `router-id 192.0.2.1`, then on the interface
`ip ospf 1 area 0.0.0.0`, `ip ospf network point-to-point`. BGP:
```
router bgp 65001
 router-id 192.0.2.1
 neighbor 10.0.0.0
  remote-as 65002
  no shutdown
  address-family ipv4 unicast
   activate
```
Verify: `show ip interface brief`, `show ip route`, `show ip ospf neighbor`, `show ip bgp summary`.

## LAG (LACP)
```
interface port-channel 10
 description to-server-esx1
 no shutdown
 switchport mode trunk
 switchport trunk allowed vlan 100,200
!
interface ethernet 1/1/10
 no shutdown
 channel-group 10 mode active
!
interface ethernet 1/1/11
 no shutdown
 channel-group 10 mode active
```
- `mode active` = LACP, `passive` = LACP passive, `on` = static (no LACP).
- L2/L3 config lives on `port-channel N`; members carry only `channel-group N mode active` and
  `no switchport` (this is exactly how every LAG member looks in the real configs: a member that
  still shows `switchport access vlan 1` has no LAG). If `channel-group` is rejected, set
  `no switchport` on the port first and remove stale `switchport ...` lines.
- Convention here: port-channel number = server/peer number, `vlt-port-channel N` with the SAME
  number on both VLT peers. Fast LACP timers: `lacp rate fast` (verify, not used in the example deployment).
- Verify: `show port-channel summary`, `show lacp neighbor` (peer system, state), `show interface port-channel 10`.

## Stacking: not available — use VLT
OS10 has **no stacking**. Two switches as one logical L2 pair is **VLT** (Virtual Link
Trunking, MLAG): dual-homed LAGs to servers/switches, both peers forward, they stay separate
devices with separate configs (keep VLANs identical on both!).
```
vlt-domain 1
 backup destination 192.168.250.2                 # the PEER's mgmt1/1/1 address (on the peer it is .1)
 discovery-interface ethernet1/1/53-1/1/54        # the VLTi: two 100G ports, no space after "ethernet"
 peer-routing
 primary-priority 4096                            # lower = primary: 4096 on core-a, 8192 on core-b
 vlt-mac 02:00:00:00:00:01                        # identical on both peers
!
interface ethernet1/1/53                          # VLTi member (same on 1/1/54)
 description VLTi
 no shutdown
 no switchport
 mtu 9216
 flowcontrol receive off
 flowcontrol transmit off
!
interface mgmt1/1/1                               # carries the VLT backup link
 no shutdown
 no ip address dhcp
 ip address 192.168.250.1/24                      # peer: 192.168.250.2/24
 no ipv6 enable
!
interface port-channel 20
 description to-server
 no shutdown
 switchport mode trunk
 switchport trunk allowed vlan 100,200
 vlt-port-channel 20                              # same ID on both peers
```
- Verify: `show vlt 1`, `show vlt 1 mismatch`, `show vlt 1 backup-link`, `show vlt 1 vlt-port-detail`.
- Breaking the VLTi or changing `vlt-domain` on a live pair causes split-brain/outages:
  approval, one peer at a time, and tell the operator which peer you touch.
- Many VLT mismatches are VLAN/allowed-VLAN differences between peers: compare both configs.

## Spanning tree
```
spanning-tree rstp priority 0                     # core-a (root); core-b has 4096. Mode is RSTP, not printed as it is the default here
interface ethernet 1/1/5
 spanning-tree port type edge                     # host port (portfast-like) (verify, not used in the example deployment)
 spanning-tree bpduguard enable                   # (verify)
```
Server ports in the real configs carry no edge/bpduguard settings. VLT peers must run the same
STP mode and a consistent priority plan. `show spanning-tree brief`.

## Management
In the example deployment the switches are managed IN-BAND through an SVI (VLAN 7 "Management",
10.0.7.0/24, NTP/DHCP server 10.0.7.1, no default route configured). `mgmt1/1/1` is only the
VLT heartbeat network (192.168.250.0/24, see above), not the way in.
```
interface vlan7
 description Management
 no shutdown
 mtu 9216
 ip address 10.0.7.26/24
 ip helper-address 10.0.7.1
!
ntp server 10.0.7.1
ntp source vlan7
```
Generic OOB variant: `interface mgmt1/1/1` + `ip address ...` + `management route 0.0.0.0/0 <gw>`.
Lockout path: VLAN 7, its trunks (`port-channel1/2` allowed lists) and the port we arrive on.
Change one thing at a time, verify with a new call, and only then `write memory`.
Users/SSH (`username`, `ip ssh server enable`, `crypto`) are approval-worthy.

## RoCEv2 / lossless storage (PFC + ETS + DCBX)
RoCEv2 needs one lossless class. On OS10 that is **PFC on one priority** (here priority 3) plus an
**ETS** bandwidth guarantee and **DCBX** advertisement, set the same on every hop: switch ports,
the VLT peer, uplinks and the server NICs. OS10 only advertises its DCB settings (it does not
accept the peer's, no autoconfiguration), so both ends are configured by hand. A mismatch gives
drops, pause storms or silently lossy RDMA. Source of the block below: the real configs of the
example VLT pair (identical on both peers). Verification commands and the ECN/DSCP remarks come from
Dell's 10.5.x guides ("Configure RoCE on the switch") which could NOT be read in full:
(verify) them on 10.4.3.11 and against the Dell guide for the release before relying on them.

Global (once per switch; do not touch it when adding a server):
```
dcbx enable
class-map type network-qos DefaultTraffic
 match qos-group 0
class-map type network-qos RDMA
 match qos-group 3
class-map type network-qos ControlTraffic
 match qos-group 5
class-map type queuing Q0
 match queue 0
class-map type queuing Q3
 match queue 3
class-map type queuing Q5
 match queue 5
trust dot1p-map trust_map
 qos-group 0 dot1p 0-2,4
 qos-group 3 dot1p 3
 qos-group 5 dot1p 5-7
qos-map traffic-class queue-map
 queue 0 qos-group 0-2,4
 queue 3 qos-group 3
 queue 5 qos-group 5-7
policy-map type queuing ets-policy
 class Q0
  bandwidth percent 18
 class Q3
  bandwidth percent 80
 class Q5
  bandwidth percent 2
policy-map type network-qos pfc-policy
 class RDMA
  pause
  pfc-cos 3
system qos
 trust-map dot1p trust_map
 ets mode on
```
Meaning: priority (dot1p/PCP) 3 = qos-group 3 = queue 3 = the lossless RDMA class with 80% ETS;
0-2,4 are normal traffic (18%); 5-7 control (2%). An empty `class-map type application class-iscsi`
and `policy-map type application policy-iscsi` are defaults.

Per RoCE port (on BOTH VLT peers, every member of the server's LAG) the member-port block shown in
the example-deployment section below (`ethernet1/1/1`): `mtu 9216`, `flowcontrol receive off` + `flowcontrol transmit off`
(802.3x pause off, PFC instead), `priority-flow-control mode on`, the two `service-policy` lines,
`ets mode on`, `qos-map traffic-class queue-map`, `dcbx version ieee`. Ordinary ports keep
`flowcontrol receive on` and none of this: PFC is not enabled "just in case".

Adding a RoCE server = the LAG recipe plus this block on its member ports on BOTH VLT peers,
then `vlt-port-channel N` on both. The server must agree: IEEE DCBX, PFC only on priority 3,
RoCE traffic marked PCP 3, ETS matching, MTU 9216 (check, do not configure the server from here).

**Check before you touch or extend it: the trust mode.** The example deployment trusts `dot1p`, i.e. the
PCP bits of an 802.1Q tag. But the storage VLAN 20 (`Storage`) is the UNTAGGED native VLAN of
the server LAGs (`switchport access vlan 20`, not in `allowed vlan`); untagged frames carry no
PCP and fall into qos-group 0 (lossy). So PFC only protects RoCE frames that arrive tagged with
PCP 3. Dell's RoCEv2 example classifies by DSCP instead (`trust-map dscp ...`, RoCEv2 marks DSCP
26 / priority 3) (verify). Do not assume which one is in use: ask the operator how the NICs mark
and tag the storage traffic, and look at the counters below. Switching the global trust map or
adding ECN is a design change for the whole switch pair: approval, both peers, a window.

ECN: the example has no WRED/ECN profile (PFC only). Dell's example adds a WRED profile with
`random-detect ecn` attached to the RoCE queue and tuned thresholds (verify exact syntax in the
guide for the release). Do not add it unasked.

Verify after any change, per RoCE port (verify the exact command names on 10.4.3.11):
- `show running-configuration interface ethernet 1/1/1` — the block is complete
- `show lldp dcbx interface ethernet 1/1/1 pfc detail` (and `ets detail`) — operational PFC/ETS;
  "DCBX feature not enabled" = DCBX is off globally or on the interface
- `show interface ethernet 1/1/1 priority-flow-control details` — PFC state and rx/tx pause counts
  per priority (pauses on priority 3 are normal under load; a constantly rising count = a problem)
- `show queuing statistics interface ethernet 1/1/1` (add `wred` for ECN marks) — drops per queue;
  drops on queue 3 mean the lossless class is not working end to end
- `show interface ethernet 1/1/1` — MTU, errors; `show vlt 1 mismatch` — peers agree

Approval-worthy here: any change to the global QoS/DCB objects above, `system qos`, `dcbx`,
`pfc-cos`, bandwidth percents, trust map, PFC on/off for a port that carries traffic, and
removing a port from the RoCE profile. PFC changes pause traffic: do ports one at a time.

## Example deployment (anonymized, from a real VLT pair)
Reuse these shapes instead of the generic templates above. Both peers get every change.
- **VLANs are only SVIs**: `interface vlanN` + `description` + `no shutdown` (+ `mtu 9216` for
  storage/private VLANs). Only VLAN 7 has an IP: the switches do L2 only, routing is elsewhere.
  VLAN names live in `description` (`Management`, `Internet`, `Storage`, `Customer-A`, ...).
  `interface vlan1` is `shutdown`. A new VLAN must be created on BOTH VLT peers and then added to
  the `switchport trunk allowed vlan` of the relevant port-channels on both.
- **Free ports**: `description --free--`, `no shutdown`, `switchport access vlan 1`,
  `flowcontrol receive on`. To use one, change the description and the access VLAN; to free it
  again put exactly these lines back.
- **Single-homed access port** (customer/appliance, e.g. 1/1/18):
  `description <host>`, `no shutdown`, `switchport access vlan 1003`, `mtu 9216`,
  `flowcontrol receive on`, `flowcontrol transmit off`. Some 1G devices add `speed 1000`.
- **Single trunk port** (carrier, 1/1/46): `switchport mode trunk` + `switchport trunk allowed vlan 10,900,...`
  + `flowcontrol receive on`.
- **Dual-homed server (VLT LAG)** = a `port-channelN` (description `srv-38`, `no shutdown`,
  `switchport mode trunk`, `switchport access vlan 20` = untagged storage VLAN, `switchport trunk
  allowed vlan 7,10,100,...`, `mtu 9216`, `vlt-port-channel N`) plus one member port per switch:
```
interface ethernet1/1/1
 description srv-38
 no shutdown
 channel-group 10 mode active
 no switchport
 mtu 9216
 flowcontrol receive off
 flowcontrol transmit off
 priority-flow-control mode on
 service-policy input type network-qos pfc-policy
 service-policy output type queuing ets-policy
 ets mode on
 qos-map traffic-class queue-map
 dcbx version ieee
```
  The last 6 lines are the DCB/PFC/ETS profile for RDMA/NVMe storage traffic (global
  `system qos`, `policy-map`, `trust dot1p-map` stay untouched). Copy them for storage servers
  (the storage servers); older servers' LAG members use the same block here too. The uplink LAG to
  the access switch `acc-2` (`port-channel2`, members 1/1/45) uses the PFC lines without `dcbx`.
- **Uplinks to the Junos EX4300 switches**: `port-channel1` (`2x10G to acc-1`: member 1/1/47 on each
  VLT peer, allowed VLANs 7,100,500,1000-1004) and `port-channel2` (`2x25G to acc-2`: member 1/1/45
  on each peer). The Junos side is one `ae0` with one link to `core-a` and one to `core-b`. These
  allowed lists are what limits which VLANs reach the EX switches.
- **Per-peer differences are normal** (`system identifier 1|2`, IPs, `primary-priority`, STP
  priority, which ports are in use): never push core-a's config to core-b wholesale; compare
  the relevant `interface` sections of both with `show running-configuration interface ...`.
- Port plan: 1/1/1-48 are server/uplink ports (the LAGs are described as 10G and 25G, the
  model is not stated in the config: `show version`), 1/1/49-54 are 100G (`interface breakout
  1/1/49 map 100g-1x`); 1/1/53-54 are the VLTi, 1/1/45 and 1/1/47 the uplinks to `acc-2` and `acc-1`.
  (1/1/48 was described "acc-1b" but is a plain access port: a leftover, ask before touching.)
- Not configured on the example switches (so do not assume them): VRRP/routing protocols, LLDP tuning,
  syslog, AAA beyond local users, SSH tuning. SNMP is `community public ro` (read-only, insecure).

## Approval-worthy (the operator must say yes first)
`reload`, `write erase`, `delete startup-configuration`, `image install`, `boot system`,
changing switch operating mode, `no interface vlan <existing>`, removing a port-channel or
`vlt-domain`, breakout/port-group changes, anything touching `mgmt`/`management route`/SSH/users,
and `write memory` itself when it would also persist changes you did not make. The platform
does not stop them: apply the list yourself.

## Checks after any change
- `show interface status` (all ports), `show interface ethernet 1/1/5` (counters, errors)
- `show vlan`, `show mac address-table [interface ethernet 1/1/5]`, `show lldp neighbors`
- `show port-channel summary`, `show lacp neighbor`, `show vlt 1`, `show spanning-tree brief`
- `show ip interface brief`, `show ip route`, `show logging log-file | last 30` (verify the pipe) 
- `show running-configuration interface ethernet 1/1/5` to leave the operator the resulting snippet.
