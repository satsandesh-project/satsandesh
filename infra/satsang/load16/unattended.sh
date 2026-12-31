#!/usr/bin/env bash
# The whole load test with nobody watching: wait for the agreed hour, then up, voices, baseline,
# smoke, the five runs, and down. Started on the server so that it outlives the laptop:
#
#   START_AT="2026-12-31 14:00 +0530" UNTIL="2026-12-31 17:00 +0530" CHROME=1 \
#     WEIGHTS_FROM=<volume> nohup bash infra/satsang/load16/unattended.sh > ../unattended.log 2>&1 &
#
# It stops, kills what it was doing and takes the stack down when
#   - anyone creates the file STOP beside the work folder (touch ~/veerendra/_w16/STOP), or
#   - the host's MemAvailable falls under 4 GB (TARGETS.md), or
#   - a step fails, the smoke run shows the test itself is broken, or UNTIL is reached.
# It starts nothing if a w16 project already exists: that is somebody's, and `down` would remove it.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
export WORK="${WORK:-$(dirname "$REPO")/work}"
STOP="$(dirname "$WORK")/STOP"
HOST="${HOST:-$HERE/host.sh}"
DOCKER="${DOCKER:-docker}"
MEMINFO="${MEMINFO:-/proc/meminfo}"
PYTHON="${PYTHON:-python3}"
POLL="${POLL:-5}"
MIN_GB=4
RUN_NEEDS_S=1500 # 90 s of lead, 20 minutes, and collecting what it left

say() { echo "== $(date '+%H:%M:%S %z') $*"; }
refuse() { say "not starting: $*"; exit 2; }
available_gb() { awk '/^MemAvailable:/ {printf "%d", $2/1048576}' "$MEMINFO"; }

[ -n "${START_AT:-}" ] || refuse "set START_AT to the agreed time"
[ -n "${UNTIL:-}" ] || refuse "set UNTIL to the end of the agreed slot"
start=$(date -d "$START_AT" +%s) || refuse "cannot read START_AT"
until=$(date -d "$UNTIL" +%s) || refuse "cannot read UNTIL"
[ "$(date +%s)" -le $((start + 1800)) ] || refuse "START_AT is more than 30 minutes ago"
[ "$until" -gt "$start" ] || refuse "UNTIL is not after START_AT"
[ ! -e "$STOP" ] || refuse "$STOP exists"

# why everything has to stop now, or nothing
reason() {
  if [ -e "$STOP" ]; then
    echo "the STOP file is there"
  elif [ "$(available_gb)" -lt "$MIN_GB" ]; then
    echo "memory: under $MIN_GB GB available"
  elif [ "$(date +%s)" -ge "$until" ]; then
    echo "the slot is over (UNTIL)"
  fi
}

CHILD=""
STARTED=0

kill_child() {
  [ -n "$CHILD" ] && kill -0 "$CHILD" 2>/dev/null || return 0
  kill -TERM -- "-$CHILD" 2>/dev/null
  # its own cleanup runs on the way out; killed outright only if that hangs
  for _ in $(seq 1 180); do
    kill -0 "$CHILD" 2>/dev/null || break
    sleep 1
  done
  kill -KILL -- "-$CHILD" 2>/dev/null
  wait "$CHILD" 2>/dev/null
}

take_down() {
  kill_child
  [ "$STARTED" = 1 ] || return 0
  STARTED=0
  say "taking the stack down"
  if bash "$HOST" down; then
    # made-up people's tokens and throwaway secrets: nothing to keep once the stack is gone
    rm -f "$WORK/env" "$WORK"/results/*/people.json
  else
    say "DOWN FAILED: run 'host.sh down' by hand"
  fi
}
trap take_down EXIT
trap 'exit 143' INT TERM HUP

# one step of host.sh, in its own process group so that all of it can be stopped
step() {
  local why
  why="$(reason)"
  [ -z "$why" ] || { say "stopping before '$*': $why"; exit 3; }
  say "step: $*"
  set -m
  bash "$HOST" "$@" </dev/null &
  CHILD=$!
  set +m
  while kill -0 "$CHILD" 2>/dev/null; do
    why="$(reason)"
    [ -z "$why" ] || { say "stopping '$*': $why"; exit 3; }
    sleep "$POLL"
  done
  wait "$CHILD" || { say "'$*' failed"; exit 1; }
  CHILD=""
}

say "waiting until $START_AT (to stop: touch $STOP)"
while [ "$(date +%s)" -lt "$start" ]; do
  why="$(reason)"
  [ -z "$why" ] || { say "stopped while waiting: $why"; exit 3; }
  sleep "$POLL"
done

existing="$($DOCKER ps -aq --filter label=com.docker.compose.project=w16)" || refuse "docker does not answer"
[ -z "$existing" ] || refuse "a w16 project already exists"

STARTED=1
step up
step voices
step run baseline
step run smoke
problems="$($PYTHON "$HERE/report.py" smoke "$WORK/results/smoke/report.json")" || {
  say "the smoke run shows the test is broken, so no long run is made:"
  echo "$problems"
  exit 1
}

skipped=0
for name in a b c d cl; do
  if [ $((until - $(date +%s))) -lt "$RUN_NEEDS_S" ]; then
    say "not enough time left in the slot for run $name: not started"
    skipped=1
    continue
  fi
  step run "$name"
  [ ! -e "$WORK/results/$name/STOPPED_LOW_MEMORY" ] || { say "run $name stopped on memory"; exit 3; }
done
take_down
say "finished; results in $WORK/results"
exit "$skipped"
