"""Checks the running EVPN-VXLAN fabric. Start it first:  docker compose up -d --build"""
import re
import time

from conftest import docker_cmd, mac_of, ping, sh, vtysh_json, wait_for

LOOPBACKS = {"spine1": "10.0.0.1", "spine2": "10.0.0.2", "leaf1": "10.0.0.11", "leaf2": "10.0.0.12"}


def full_ospf_neighbors(router):
    data = vtysh_json(router, "show ip ospf neighbor")
    neigh = data.get("neighbors", {})
    states = [n.get("nbrState", n.get("state", "")) for lst in neigh.values() for n in lst]
    return {rid for rid, lst in neigh.items() if any("Full" in n.get("nbrState", n.get("state", "")) for n in lst)}, states


def evpn_peers_established(router):
    data = vtysh_json(router, "show bgp l2vpn evpn summary")
    peers = data.get("peers", {})
    return {ip for ip, p in peers.items() if p.get("state") == "Established"}


# 1. Underlay --------------------------------------------------------------
def test_ospf_neighbors_full_on_every_router():
    expected = {"spine1": {"10.0.0.11", "10.0.0.12"}, "spine2": {"10.0.0.11", "10.0.0.12"},
                "leaf1": {"10.0.0.1", "10.0.0.2"}, "leaf2": {"10.0.0.1", "10.0.0.2"}}
    for router, peers in expected.items():
        wait_for(lambda r=router, p=peers: full_ospf_neighbors(r)[0] == p, what=f"OSPF Full on {router}")


def test_loopbacks_reachable_over_underlay():
    for target in ("10.0.0.1", "10.0.0.2", "10.0.0.12"):
        assert sh("leaf1", "ping", "-c", "2", "-W", "2", "-I", "10.0.0.11", target).returncode == 0, target


# 2. Overlay control plane -------------------------------------------------
def test_bgp_evpn_sessions_established():
    for leaf in ("leaf1", "leaf2"):
        wait_for(lambda l=leaf: evpn_peers_established(l) == {"10.0.0.1", "10.0.0.2"},
                 what=f"EVPN sessions on {leaf}")
    for spine in ("spine1", "spine2"):
        wait_for(lambda s=spine: evpn_peers_established(s) == {"10.0.0.11", "10.0.0.12"},
                 what=f"EVPN sessions on {spine}")


def test_vni_100_and_type3_flood_list():
    out = sh("leaf1", "vtysh", "-c", "show evpn vni 100").stdout
    assert "VNI: 100" in out and "10.0.0.12" in out     # remote VTEP learned via type-3
    fdb = sh("leaf1", "bridge", "fdb", "show", "dev", "vxlan100").stdout
    assert "00:00:00:00:00:00 dst 10.0.0.12" in fdb      # BUM flooding goes to leaf2


# 3. Data plane -------------------------------------------------------------
def test_host_to_host_ping_across_fabric():
    wait_for(lambda: ping("host1", "10.100.0.12"), what="host1 -> host2 ping")
    assert ping("host2", "10.100.0.11")


def test_evpn_type2_mac_routes():
    ping("host1", "10.100.0.12")                       # make sure both MACs were seen
    h1, h2 = mac_of("host1"), mac_of("host2")

    def remote_macs(leaf):
        data = vtysh_json(leaf, "show evpn mac vni 100")
        return data.get("macs", {})        # FRR nests the table under "macs"

    wait_for(lambda: h2 in remote_macs("leaf1"), what="host2 MAC on leaf1")
    wait_for(lambda: h1 in remote_macs("leaf2"), what="host1 MAC on leaf2")
    m1 = remote_macs("leaf1")[h2]
    assert m1["type"] == "remote" and m1["remoteVtep"] == "10.0.0.12"
    m2 = remote_macs("leaf2")[h1]
    assert m2["type"] == "remote" and m2["remoteVtep"] == "10.0.0.11"
    routes = sh("leaf1", "vtysh", "-c", "show bgp l2vpn evpn route type macip").stdout
    assert h2 in routes                                 # learned as a BGP EVPN type-2 route


def test_no_broadcast_storm():
    """Guards against the Docker hairpin loop: idle segment must stay quiet."""
    def rx():
        return int(sh("leaf1", "cat", "/sys/class/net/vxlan100/statistics/rx_packets").stdout)
    before = rx()
    sh("host1", "sleep", "5")
    assert rx() - before < 200, "VXLAN is receiving a flood: check hairpin-guard"


def test_mtu_1450_passes_1451_is_dropped():
    # 1422 + 8 ICMP + 20 IP = 1450 bytes: fits in 1500 after 50 bytes of VXLAN overhead
    assert ping("host1", "10.100.0.12", count=2, size=1422, df=True)
    # one byte more does not fit: dropped silently, no error reaches the host
    assert not ping("host1", "10.100.0.12", count=2, size=1423, df=True)


# 4. Failover (runs last: file order) -------------------------------------
def longest_outage_seconds(ping_output, interval):
    seqs = [int(x) for x in re.findall(r"icmp_seq=(\d+)", ping_output)]
    gaps = [b - a - 1 for a, b in zip(seqs, seqs[1:])]
    return max(gaps, default=0) * interval


def test_zz_failover_when_spine1_stops():
    """Stop a spine during a fast ping. The outage must stay short (OSPF dead 3 s)."""
    interval = 0.2
    sh("host1", "sh", "-c", f"ping -i {interval} -W 1 -c 125 10.100.0.12 > /tmp/failover.txt 2>&1 &")
    time.sleep(4)
    docker_cmd("stop", "-t", "1", "evpn-spine1-1")
    try:
        time.sleep(25)
        out = sh("host1", "cat", "/tmp/failover.txt").stdout
        outage = longest_outage_seconds(out, interval)
        print(f"longest outage while spine1 stopped: {outage:.1f} s")
        assert outage <= 5, f"traffic was lost for {outage:.1f} s"
        assert evpn_peers_established("leaf1") == {"10.0.0.2"}   # spine2 carries the overlay alone
        assert ping("host2", "10.100.0.11")
    finally:
        docker_cmd("start", "evpn-spine1-1")
    wait_for(lambda: evpn_peers_established("leaf1") == {"10.0.0.1", "10.0.0.2"}, timeout=120,
             what="spine1 to rejoin")
