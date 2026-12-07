#!/bin/sh
# Entry point for the four FRR routers.
# Leaves also build the VXLAN data plane before FRR starts:
#   vxlan100 (VNI 100, UDP 4789, source = loopback) + bridge br100 + the host-facing port.
set -e

# Every router owns a /32 loopback (FRR also sets it; adding it here makes it
# exist before the VXLAN device that uses it as its source address)
ip addr add "${LOOPBACK}/32" dev lo 2>/dev/null || true

if [ "${ROLE}" = "leaf" ]; then
  # Find the host-facing interface by its Docker subnet (172.31.x.0/29),
  # because Docker does not promise eth0/eth1/eth2 ordering.
  LAN_IF=$(ip -o -4 addr show | awk '$4 ~ /^172\.31\./ {print $2; exit}')
  [ -n "$LAN_IF" ] || { echo "no LAN interface found"; exit 1; }
  # The LAN port is now a pure layer-2 bridge port: remove its Docker IP
  ip addr flush dev "$LAN_IF"

  ip link add br100 type bridge
  ip link set br100 addrgenmode none
  ip link add vxlan100 type vxlan id 100 local "${LOOPBACK}" dstport 4789 nolearning
  # 1500 underlay - 50 bytes VXLAN/UDP/IP/Ethernet overhead = 1450.
  # The kernel leaves it at 1500 when no underlay device is given, which hides the real limit.
  ip link set vxlan100 mtu 1450
  ip link set vxlan100 master br100 addrgenmode none
  ip link set "$LAN_IF" master br100
  # EVPN handles flooding with type-3 routes; don't learn remote MACs from data traffic
  bridge link set dev vxlan100 neigh_suppress on learning off
  ip link set vxlan100 up
  ip link set br100 up
  echo "VXLAN ready: vxlan100 local ${LOOPBACK}, LAN port $LAN_IF in br100"
fi

# Build the running FRR config: the template from the repo plus one stanza per
# fabric link. Docker picks the interface names, so we find them by subnet here.
# Fast timers: hello 1 s / dead 3 s. With the default 40 s dead timer a stopped
# spine black-holed about half the traffic for ~33 s (its links stay "up").
cp /config/frr.conf /etc/frr/frr.conf
for IF in $(ip -o -4 addr show | awk '$4 ~ /^10\.[12]\./ {print $2}'); do
  cat >> /etc/frr/frr.conf <<CONF
interface $IF
 ip ospf network point-to-point
 ip ospf hello-interval 1
 ip ospf dead-interval 3
!
CONF
done

exec /usr/lib/frr/docker-start
