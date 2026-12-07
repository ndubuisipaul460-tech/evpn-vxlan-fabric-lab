# evpn-vxlan-fabric-lab

![fabric](https://github.com/ndubuisipaul460-tech/evpn-vxlan-fabric-lab/actions/workflows/fabric.yml/badge.svg)

A data-centre leaf-spine fabric in Docker with FRRouting: OSPF underlay, iBGP EVPN overlay with the spines as route reflectors, and VXLAN stretching one Layer 2 segment across two leaves. A Python test suite proves each layer, including MTU limits and spine failover.

## What this lab proves

I can build and troubleshoot a modern DC fabric end to end. I know which layer does what: OSPF moves loopbacks, BGP EVPN moves MAC addresses, VXLAN carries the frames. I found and fixed four real faults on the way: a config conflict, a Docker firewall rule that silently dropped multicast, a broadcast storm caused by bridge hairpin mode, and a 33-second failover black hole. Each fix is measured and tested.

## Topology

```mermaid
flowchart TB
    s1["spine1<br/>lo 10.0.0.1<br/>BGP route reflector"]
    s2["spine2<br/>lo 10.0.0.2<br/>BGP route reflector"]
    l1["leaf1 (VTEP)<br/>lo 10.0.0.11<br/>vxlan100 + br100"]
    l2["leaf2 (VTEP)<br/>lo 10.0.0.12<br/>vxlan100 + br100"]
    h1["host1<br/>10.100.0.11/24"]
    h2["host2<br/>10.100.0.12/24"]
    s1 ---|"10.1.11.0/29"| l1
    s1 ---|"10.1.12.0/29"| l2
    s2 ---|"10.2.11.0/29"| l1
    s2 ---|"10.2.12.0/29"| l2
    l1 --- h1
    l2 --- h2
    h1 -. "same L2 segment, VNI 100" .- h2
```

| Layer | What it does here |
|---|---|
| Underlay | OSPF area 0, point-to-point links, hello 1 s / dead 3 s. Advertises the loopbacks. |
| Overlay control plane | iBGP AS 65000, `l2vpn evpn`. Leaves peer from their loopbacks with both spines; spines are route reflectors (cluster-id 10.0.0.250). `advertise-all-vni` on the leaves. |
| Overlay data plane | Linux `vxlan100` (VNI 100, UDP 4789, source = loopback, MTU 1450) in bridge `br100` with the host-facing port. MAC learning off: EVPN programs the FDB. |
| EVPN routes | Type-3 (IMET) builds the flood list for broadcast/ARP. Type-2 (MAC) tells each leaf where every host MAC lives. |

## Files

```
compose.yaml            6 lab containers + hairpin-guard, 6 point-to-point networks
configs/<router>/frr.conf   FRR templates (OSPF + BGP EVPN)
configs/daemons         which FRR daemons run
scripts/router-start.sh builds VXLAN on leaves, adds per-link OSPF settings, starts FRR
scripts/host-start.sh   puts each host on 10.100.0.0/24
scripts/hairpin-off.sh  keeps bridge hairpin mode off (see Troubleshooting 3)
host/Dockerfile         alpine + iputils (BusyBox ping has no DF option)
tests/test_fabric.py    9 tests
.github/workflows/fabric.yml   builds the fabric and runs the tests on every push
```

## Prerequisites

- Docker Engine with Compose v2 (tested: Docker Desktop on Windows 11 with WSL2, Engine 29.10; and Ubuntu in GitHub Actions)
- Python 3.11+ and `pip install -r requirements-dev.txt` for the tests
- About 1 GB RAM free

## How to run it

```bash
git clone https://github.com/ndubuisipaul460-tech/evpn-vxlan-fabric-lab.git
cd evpn-vxlan-fabric-lab
docker compose up -d --build
# give OSPF and BGP ~30 s, then look around:
docker exec evpn-leaf1-1 vtysh -c "show ip ospf neighbor"
docker exec evpn-leaf1-1 vtysh -c "show bgp l2vpn evpn summary"
docker exec evpn-leaf1-1 vtysh -c "show evpn mac vni 100"
docker exec evpn-host1-1 ping -c3 10.100.0.12
docker compose down
```

Real output from my laptop:

```
leaf1# show ip ospf neighbor
Neighbor ID     Pri State     Dead Time Address    Interface
10.0.0.1          1 Full/-       2.785s 10.1.11.2  eth2:10.1.11.3
10.0.0.2          1 Full/-       2.919s 10.2.11.2  eth0:10.2.11.3

leaf1# show bgp l2vpn evpn summary
Neighbor         V    AS   MsgRcvd MsgSent  Up/Down State/PfxRcd PfxSnt
spine1(10.0.0.1) 4 65000        11       9 00:00:15            4      4
spine2(10.0.0.2) 4 65000        13      11 00:00:19            4      4

leaf1# show bgp l2vpn evpn route   (extract)
Route Distinguisher: 10.0.0.12:2
 *>i [2]:[0]:[48]:[4a:01:f2:c8:21:92]      <- host2's MAC, type-2, from leaf2
 *=i [2]:[0]:[48]:[4a:01:f2:c8:21:92]      <- same route via the second spine
```

## How to test it

```bash
pip install -r requirements-dev.txt
pytest -v -s tests
```

Real result on my laptop:

```
test_ospf_neighbors_full_on_every_router PASSED
test_loopbacks_reachable_over_underlay PASSED
test_bgp_evpn_sessions_established PASSED
test_vni_100_and_type3_flood_list PASSED
test_host_to_host_ping_across_fabric PASSED
test_evpn_type2_mac_routes PASSED
test_no_broadcast_storm PASSED
test_mtu_1450_passes_1451_is_dropped PASSED
test_zz_failover_when_spine1_stops   longest outage while spine1 stopped: 2.0 s   PASSED
9 passed in 89.83s
```

- **MTU**: a 1450-byte IP packet with DF crosses the fabric; 1451 bytes is dropped **silently** (no "frag needed" reaches the host). That is the classic VXLAN black hole: 50 bytes of overhead on a 1500-byte underlay. Real fix in production: jumbo frames (9000+) on the underlay.
- **Failover**: the test pings every 0.2 s, stops spine1, and measures the longest gap. It fails if traffic is lost for more than 5 s.

## Troubleshooting log

1. **ospfd rejected my config: "Failure to communicate[13] to ospfd, line: network 10.1.0.0/16 area 0".** I had `ip ospf area 0` on the loopback *and* `network` statements. FRR allows one method or the other, not both. Fix: only `network` statements, loopbacks included (`network 10.0.0.0/24 area 0`).
2. **No OSPF neighbours, every router was DR on every link, but unicast ping worked.** Both sides sent hellos and had joined 224.0.0.5. I checked Docker's firewall in the VM and found `-A DOCKER-INTERNAL ! -d 10.1.11.0/29 -i br-... -j DROP`: on `internal: true` networks Docker drops anything leaving the bridge for an address outside the subnet. That kills OSPF multicast, VXLAN between loopbacks and the host traffic on 10.100.0.0/24. Fix: normal (not internal) bridge networks.
3. **Broadcast storm: 25,366 ARP broadcasts in 3 s, ~13,000 VXLAN packets/s, ping failing.** leaf2 showed host1's MAC as *local* with MAC-mobility sequence 607: the MAC was flapping between leaves. Docker Desktop had set `hairpin_mode=1` on every bridge port, so a frame a leaf flooded out of its LAN port came straight back in, was learned as local and flooded into VXLAN again. Fix: `hairpin-guard`, a small container in the host network namespace that sets `hairpin_mode=0` on the lab bridges and keeps it off. After the fix: 2 packets in 3 s on an idle segment, and a test (`test_no_broadcast_storm`) guards it.
4. **Type-2 test timed out although the MACs were there.** FRR's JSON nests the table under `"macs"`; my test read the top level. Test bug, fixed.
5. **Stopping spine1 lost 67 % of pings for about 33 s.** A stopped container leaves its veth to the Docker bridge up, so OSPF only noticed after the 40 s dead timer; meanwhile ECMP still hashed half the flows to the dead spine. Fix: point-to-point links with hello 1 s / dead 3 s. Measured outage after the fix: **2.0 s** on my laptop and **2.6 s** on the GitHub Actions runner. (BFD would make it sub-second; that is my next step.)
6. **vxlan100 had MTU 1500.** Without an underlay device the kernel does not subtract the overhead, which hides the real limit. Fix: set MTU 1450 explicitly.
7. **The first CI run failed in 16 s: `exec: "/scripts/router-start.sh": permission denied`.** I built on Windows, where NTFS has no executable bit, so `chmod +x` never reached git (mode 100644). Docker Desktop ignored it; the Linux runner did not. Fix: `git update-index --chmod=+x scripts/*.sh`. The next run passed.

## What I learned

- Debug a fabric layer by layer: link, OSPF adjacency, loopback reachability, BGP session, EVPN routes, FDB, then the data plane.
- "Everything is up but nothing works" often means something is silently dropping a protocol, here multicast. Look at the hellos on both ends, then at the firewall.
- MAC flapping (high MAC-mobility sequence numbers) is the fingerprint of a Layer 2 loop.
- A failover test must measure the outage time; "ping works afterwards" hides a 30-second black hole.
- VXLAN overhead is real: plan the underlay MTU first.
