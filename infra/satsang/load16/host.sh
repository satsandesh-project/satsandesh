#!/usr/bin/env bash
# The Week 16 load test on the shared server, run from a worktree of this branch:
#
#   infra/satsang/load16/host.sh check      write the settings and read the compose files; starts nothing
#   infra/satsang/load16/host.sh up         the stack (project w16), from existing AI images
#   infra/satsang/load16/host.sh voices     the synthetic recordings and the discourse
#   infra/satsang/load16/host.sh run NAME   baseline | smoke | a | b | c | d | cl
#   infra/satsang/load16/host.sh down       remove everything named w16
#   (unattended.sh runs all of these by itself)
#
# It touches only containers, images and volumes named w16. Stop rule (TARGETS.md): a run is
# killed when the host's MemAvailable falls under 4 GB.
#
# Settings: WORK (default: ../work beside the worktree); WEIGHTS_FROM, a volume holding the model
# weights, copied read-only into w16_ai_models by `up` (ask its owner first); CHROME=1, to add
# three real headless Chrome listeners (`up` then downloads Debian's chromium into their image).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
WORK="${WORK:-$(dirname "$REPO")/work}"
NET=w16_default
MIN_GB=4
CHROME="${CHROME:-0}"
cd "$REPO"

compose() {
  docker compose -p w16 --env-file "$WORK/env" \
    -f docker-compose.yml -f docker-compose.ai.yml -f docker-compose.satsang.yml \
    -f infra/satsang/docker-compose.gate.yml -f docker-compose.tls.yml \
    -f infra/satsang/load16/docker-compose.load16.yml "$@"
}

say() { echo "== $(date +%H:%M:%S) $*"; }
rand() { head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'; }
available_gb() { awk '/^MemAvailable:/ {printf "%d", $2/1048576}' /proc/meminfo; }

host_state() {
  say "host: available $(available_gb) GB, load $(cut -d' ' -f1-3 /proc/loadavg), $(docker ps -q | wc -l) containers"
}

need_memory() {
  [ "$(available_gb)" -ge "$1" ] || { echo "only $(available_gb) GB available, need $1: stopping" >&2; exit 1; }
}

write_env() {
  mkdir -p "$WORK"
  [ -f "$WORK/env" ] && return 0
  umask 077
  cat > "$WORK/env" <<EOF
POSTGRES_USER=w16
POSTGRES_PASSWORD=$(rand 18)
POSTGRES_DB=w16
GATEWAY_JWT_SECRET=$(rand 32)
GATEWAY_VAPID_PRIVATE_KEY=example-no-push-in-this-test
GATEWAY_VAPID_PUBLIC_KEY=example-no-push-in-this-test
AUTH_MODE=jwt
SATSANG_HOOK_SECRET=$(rand 24)
SATSANG_PUBLIC_HOST=127.0.0.1
SATSANG_RTMP_HOST_PORT=12935
TLS_HOST=caddy
CADDY_TLS_HOST_PORT=443
ALLOWED_ORIGINS=https://caddy
GATE_GGUF_DIR=$HOME/veerendra/models
GATE_CADDYFILE=$WORK/Caddyfile
LOAD16_PAGE=$WORK/page
EOF
  umask 022
}

# The stack's Caddyfile with one route more (the Chrome listeners' page), and that page's files.
write_page() {
  rm -rf "$WORK/page"
  mkdir -p "$WORK/page"
  cp "$HERE"/page/* clients/elder-app/assets/satsang_player.js \
    clients/elder-app/assets/satsang_cards.js clients/elder-app/assets/vendor/hls.min.js "$WORK/page/"
  awk '{ print } $0 == ":80 {" { print "\thandle_path /load16/* {\n\t\troot * /srv/load16\n\t\tfile_server\n\t}" }' \
    infra/caddy/Caddyfile > "$WORK/Caddyfile"
  grep -q 'handle_path /load16/' "$WORK/Caddyfile" || { echo "no ':80 {' line in the Caddyfile" >&2; exit 1; }
  chmod 755 "$WORK/page"
  chmod 644 "$WORK"/page/* "$WORK/Caddyfile"
}

up() {
  host_state
  need_memory 16
  write_env
  write_page
  for s in speech mt render moderation ai-services; do docker tag "w15-$s" "w16-$s"; done
  say "building gateway, media server and listener"
  compose build -q gateway satsang
  docker build -q -t w16-listener -f "$HERE/Dockerfile.listener" "$HERE" >/dev/null
  if [ "$CHROME" = 1 ]; then
    docker build -q -t w16-chrome -f "$HERE/Dockerfile.chrome" "$HERE" >/dev/null \
      || say "the Chrome image did not build: the runs go ahead without browsers"
  fi
  if [ -n "${WEIGHTS_FROM:-}" ]; then
    say "copying weights from $WEIGHTS_FROM (read-only)"
    docker volume create w16_ai_models >/dev/null
    docker run --rm --entrypoint sh -v "$WEIGHTS_FROM":/from:ro -v w16_ai_models:/to \
      w16-listener -c 'cp -a /from/. /to/'
  fi
  compose up -d --no-build postgres gateway speech mt render moderation satsang caddy
  say "waiting for healthy services"
  for s in postgres gateway speech mt render moderation satsang; do
    for _ in $(seq 1 120); do
      [ "$(docker inspect -f '{{.State.Health.Status}}' "w16-$s-1" 2>/dev/null)" = healthy ] && break
      sleep 5
    done
    say "$s: $(docker inspect -f '{{.State.Health.Status}}' "w16-$s-1")"
    [ "$(docker inspect -f '{{.State.Health.Status}}' "w16-$s-1")" = healthy ] \
      || { echo "$s never became healthy" >&2; exit 1; }
  done
  for _ in $(seq 1 30); do
    compose cp caddy:/data/caddy/pki/authorities/local/root.crt "$WORK/root.crt" >/dev/null 2>&1 && break
    sleep 2
  done
  chmod 644 "$WORK/root.crt"
  compose cp "$HERE/seed.py" gateway:/tmp/seed.py
  compose cp "$HERE/watch.py" gateway:/tmp/watch.py
  host_state
}

voices() {
  mkdir -p "$WORK/q"
  compose cp "$HERE/texts.json" render:/tmp/texts.json
  compose cp infra/pranams/gate15/synth.py render:/tmp/synth.py
  compose exec -T render python /tmp/synth.py /tmp/texts.json
  rm -rf "$WORK/voices"
  compose cp render:/tmp/voices "$WORK/voices"
  for name in te-1 te-2 te-3 hi-1 hi-2 hi-3 message-te; do
    ffmpeg -nostdin -y -loglevel error -i "$WORK/voices/$name.wav" -c:a libopus -b:a 32k "$WORK/q/$name.webm"
    ffprobe -v error -show_entries format=duration -of csv=p=0 "$WORK/voices/$name.wav" \
      | awk '{printf "%d\n", $1*1000}' > "$WORK/q/$name.ms"
  done
  printf "file '%s'\n" "$WORK"/voices/stream-*.wav > "$WORK/discourse.txt"
  ffmpeg -nostdin -y -loglevel error -f concat -safe 0 -i "$WORK/discourse.txt" "$WORK/discourse.wav"
  say "recordings ready"
}

PUBLISHER=""
SAMPLER=""

kill_load() {
  ids="$(docker ps -aq --filter 'name=^w16-listener-' --filter 'name=^w16-chrome-' \
    --filter 'name=^w16-driver$')"
  [ -n "$ids" ] && docker rm -f $ids >/dev/null
  [ -n "$PUBLISHER" ] && kill -CONT "$PUBLISHER" 2>/dev/null && kill "$PUBLISHER" 2>/dev/null
  [ -n "$SAMPLER" ] && kill "$SAMPLER" 2>/dev/null
  return 0
}

field() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$1" "$2"; }

waiting_jobs() {
  tail -n 1 "$1" | python3 -c 'import json,sys
s=json.loads(sys.stdin.read() or "{}")
print(sum(n for k,n in s.get("jobs",{}).items() if k.endswith((":queued",":running"))))'
}

sleep_until() { local left=$(( $1 - $(date +%s) )); [ "$left" -gt 0 ] && sleep "$left"; return 0; }

run() {
  local name=$1 mode=run listeners=60 duration=1200 cards=0 busy=0 ask=0 drop=0 loss=""
  local ask_from=120 ask_over=120
  case "$name" in
    baseline) mode=baseline; listeners=0; duration=600 ;;
    smoke) listeners=3; duration=240; cards=1; busy=1; ask=1; ask_from=30; ask_over=10 ;;
    a) ;;
    b) cards=1 ;;
    c) cards=1; busy=1; ask=1 ;;
    d) cards=1; busy=1; ask=1; drop=1 ;;
    cl) cards=1; busy=1; ask=1; loss="2%" ;;
    *) echo "unknown run $name" >&2; exit 2 ;;
  esac
  local out="$WORK/results/$name"
  [ -e "$out" ] && { echo "$out exists: move it away first" >&2; exit 1; }
  mkdir -p "$out/listeners"
  host_state
  need_memory $((MIN_GB + 2))
  trap kill_load EXIT
  trap 'exit 143' INT TERM # leave: the EXIT trap cleans up

  compose exec -T -e PYTHONPATH=/app gateway python /tmp/seed.py
  compose cp gateway:/tmp/load16_people.json "$out/people.json"
  chmod 600 "$out/people.json"
  local sid key t0
  sid="$(field "$out/people.json" session)"
  key="$(field "$out/people.json" stream_key)"
  t0=$(( $(date +%s) + 90 ))

  # the URL carries the key, and ffmpeg prints URLs in its errors: the log stays in $WORK
  ffmpeg -nostdin -loglevel error -re -stream_loop -1 -i "$WORK/discourse.wav" -vn \
    -c:a aac -b:a 64k -ac 1 -ar 44100 -f flv "rtmp://127.0.0.1:12935/live/$sid?key=$key" \
    > "$out/ffmpeg.log" 2>&1 &
  PUBLISHER=$!

  compose exec -T -e PYTHONPATH=/app gateway sh -c 'rm -f /tmp/load16_stop; exec python /tmp/watch.py "$0" "$1"' \
    "$sid" $((duration + 1200)) > "$out/watch.jsonl" &
  local watcher=$!

  (
    while :; do
      python3 "$HERE/sample.py" w16 >> "$out/stats.jsonl" || true
      if [ "$(available_gb)" -lt "$MIN_GB" ]; then
        touch "$out/STOPPED_LOW_MEMORY"
        docker ps -q --filter 'name=^w16-listener-' --filter 'name=^w16-chrome-' \
          | xargs -r docker rm -f >/dev/null
        docker rm -f w16-driver >/dev/null 2>&1
        kill "$PUBLISHER" 2>/dev/null
        break
      fi
      sleep 8
    done
  ) &
  SAMPLER=$!

  local common=(--network "$NET" -e "T0=$t0" -e "DURATION=$duration" -e PEOPLE=/seed/people.json
    -e QUESTIONS=/seed/q -v "$out/people.json:/seed/people.json:ro" -v "$WORK/q:/seed/q:ro")
  docker run -d --name w16-driver "${common[@]}" -e NOSHAPE=1 -e "MODE=$mode" -e "CARDS=$cards" \
    -e "BUSY=$busy" -e API=http://gateway:8000 -e HLS=http://satsang:8080 \
    w16-listener python -u driver.py >/dev/null
  local i
  for ((i = 0; i < listeners; i++)); do
    docker run -d --name "w16-listener-$i" "${common[@]}" --cap-add NET_ADMIN \
      -e "INDEX=$i" -e BASE=https://caddy -e CAFILE=/seed/root.crt -e "ASK=$ask" -e "LOSS=$loss" \
      -e "ASK_FROM_S=$ask_from" -e "ASK_OVER_S=$ask_over" \
      -v "$WORK/root.crt:/seed/root.crt:ro" w16-listener >/dev/null
  done
  local browsers=0
  [ "$CHROME" = 1 ] && [ "$mode" = run ] && docker image inspect w16-chrome >/dev/null 2>&1 \
    && browsers=3
  for ((i = 0; i < browsers; i++)); do
    docker run -d --name "w16-chrome-$i" "${common[@]}" --cap-add NET_ADMIN --shm-size 256m \
      -e "INDEX=$i" -e BASE=https://caddy -e "LOSS=$loss" w16-chrome >/dev/null \
      || say "browser $i did not start"
  done
  say "run $name: $listeners listeners and $browsers browsers, starts in $((t0 - $(date +%s))) s, lasts ${duration}s"

  if [ "$drop" = 1 ]; then
    sleep_until $((t0 + 600))
    say "stream silent for 20 s (the connection stays open)"
    kill -STOP "$PUBLISHER"
    sleep 20
    kill -CONT "$PUBLISHER"
  fi
  sleep_until $((t0 + duration))
  # a listener prints its stalls last, after a request still in flight has been answered
  local running
  running="$(docker ps -q --filter 'name=^w16-listener-' --filter 'name=^w16-chrome-' \
    --filter 'name=^w16-driver$')"
  [ -n "$running" ] && timeout --foreground 150 docker wait $running >/dev/null || true
  [ -e "$out/STOPPED_LOW_MEMORY" ] && say "STOPPED: memory fell under $MIN_GB GB"

  for ((i = 0; i < listeners; i++)); do
    docker logs "w16-listener-$i" > "$out/listeners/$i.jsonl" 2> "$out/listeners/$i.err" || true
  done
  for ((i = 0; i < browsers; i++)); do
    mkdir -p "$out/chrome"
    docker logs "w16-chrome-$i" > "$out/chrome/$i.jsonl" 2> "$out/chrome/$i.err" || true
  done
  docker logs w16-driver > "$out/driver.jsonl" 2> "$out/driver.err" || true
  say "waiting for the job queue to empty (at most 15 minutes)"
  local drain_until=$(( $(date +%s) + 900 ))
  while [ "$(date +%s)" -lt "$drain_until" ] && [ "$(waiting_jobs "$out/watch.jsonl")" != 0 ]; do sleep 10; done
  compose exec -T gateway touch /tmp/load16_stop
  wait "$watcher" || true
  compose logs --no-color --no-log-prefix --since $((t0 - 90)) gateway > "$out/gateway.log"
  compose logs --no-color --no-log-prefix --since $((t0 - 90)) postgres > "$out/postgres.log"
  kill_load
  trap - EXIT INT TERM

  local report_args="/results/$name"
  [ "$mode" = baseline ] && report_args="baseline /results/$name"
  docker run --rm -e NOSHAPE=1 --user "$(id -u):$(id -g)" -v "$WORK/results:/results" \
    w16-listener python report.py $report_args | tee "$out/report.json"
  host_state
}

down() {
  kill_load
  if [ -f "$WORK/env" ]; then compose down -v --remove-orphans; fi
  docker volume rm w16_ai_models >/dev/null 2>&1 || true
  for s in speech mt render moderation ai-services chrome listener gateway satsang; do
    docker image rm "w16-$s" >/dev/null 2>&1 || true
  done
  host_state
}

case "${1:-}" in
  check) write_env; write_page; compose config -q && echo "compose files ok" ;;
  up) up ;;
  voices) voices ;;
  run) run "${2:?which run}" ;;
  down) down ;;
  *) sed -n '2,16p' "$0"; exit 2 ;;
esac
