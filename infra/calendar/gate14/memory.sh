#!/usr/bin/env bash
# Peak memory of each w14 container over N seconds, from its own process tree. `docker stats` on the
# shared server reports the whole host for every container, so it cannot be used.
#   ssh user@server 'bash -s 180' < infra/calendar/gate14/memory.sh
set -u
seconds=${1:-60}
names="w14-render-1 w14-gateway-1 w14-postgres-1 w14-caddy-1"

tree_rss() { # KiB of a process and everything under it
  local pid=$1 total child
  total=$(awk '/^VmRSS:/ {print $2}' "/proc/$pid/status" 2>/dev/null)
  total=${total:-0}
  for child in $(ps -o pid= --ppid "$pid"); do
    total=$((total + $(tree_rss "$child")))
  done
  echo "$total"
}

declare -A peak
end=$((SECONDS + seconds))
while [ "$SECONDS" -lt "$end" ]; do
  for name in $names; do
    pid=$(docker inspect -f '{{.State.Pid}}' "$name" 2>/dev/null || echo 0)
    [ "${pid:-0}" -gt 0 ] || continue
    now=$(tree_rss "$pid")
    [ "$now" -gt "${peak[$name]:-0}" ] && peak[$name]=$now
  done
  sleep 1
done
for name in $names; do
  echo "$name peak $((${peak[$name]:-0} / 1024)) MiB"
done
