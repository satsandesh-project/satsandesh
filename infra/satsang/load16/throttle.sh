#!/bin/sh
# Shape THIS container's own link, then become the listener (or whatever "$@" is).
# 3G profile of TARGETS.md: 400 kbit/s down, 150 kbit/s up, 400 ms round trip (200 each way).
# LOSS=2% adds that loss in each direction, for the harder run. Needs cap NET_ADMIN.
# NOSHAPE=1 runs unshaped (the driver uses this image too).
set -eu
if [ "${NOSHAPE:-0}" != "1" ]; then
  loss=""
  [ -n "${LOSS:-}" ] && loss="loss ${LOSS}"
  # upload: what leaves eth0
  tc qdisc add dev eth0 root netem delay 200ms rate 150kbit $loss
  # download: netem only shapes what leaves a device, so what arrives goes through an ifb first
  ip link add ifb0 type ifb
  ip link set ifb0 up
  tc qdisc add dev eth0 handle ffff: ingress
  tc filter add dev eth0 parent ffff: protocol all u32 match u32 0 0 action mirred egress redirect dev ifb0
  tc qdisc add dev ifb0 root netem delay 200ms rate 400kbit $loss
fi
exec "$@"
