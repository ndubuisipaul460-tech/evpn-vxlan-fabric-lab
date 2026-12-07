#!/bin/sh
# Turn OFF hairpin mode on this lab's Docker bridges and keep it off.
#
# Why: Docker Desktop sets hairpin_mode=1 on bridge ports. A leaf floods a
# broadcast out of its LAN port, the Docker bridge reflects it straight back
# into the same port, the leaf learns the remote MAC as local and floods it
# into VXLAN again -> endless loop (we measured ~25,000 ARP/3 s).
#
# Runs in the Docker host's network namespace (network_mode: host).
# Finds the lab bridges by their subnets, so it needs no Docker API access.
while true; do
  for br in $(ip -o -4 addr show | awk '$4 ~ /^(10\.1\.|10\.2\.|172\.31\.)/ {print $2}' | sort -u); do
    for port in /sys/class/net/"$br"/brif/*; do
      [ -e "$port/hairpin_mode" ] || continue
      if [ "$(cat "$port/hairpin_mode")" != "0" ]; then
        echo 0 > "$port/hairpin_mode"
        echo "$(date +%T) hairpin off: $br $(basename "$port")"
      fi
    done
  done
  sleep 3
done
