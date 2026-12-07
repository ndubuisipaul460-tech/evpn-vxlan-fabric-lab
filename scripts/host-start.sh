#!/bin/sh
# Give the host its address on the stretched segment 10.100.0.0/24.
# Docker gave eth0 an address from its own small network; replace it.
set -e
ip addr flush dev eth0
ip addr add "${HOST_IP}/24" dev eth0
ip link set eth0 up
echo "$(hostname) is ${HOST_IP}/24 on the VXLAN segment"
exec sleep infinity
