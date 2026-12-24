#!/usr/bin/env bash
# The restore drill: take a real backup of a running stack, restore it into a FRESH Postgres container that
# shares nothing with it, and prove the restore is right and that a bad one is refused.
#
#   PG_CONTAINER=<source postgres container> [BACKUP_MEDIA_VOLUME=<media volume>] infra/backups/restore_drill.sh
#
# It creates (and always removes, even on failure) one throwaway Postgres container and, with media, one
# throwaway volume, named bkdrill-*. It touches nothing else. It checks:
#   1. a restore of a fresh backup passes every check in restore.sh (checksum, pg_restore, row counts of every
#      table, Alembic revision, and with media the files' bytes and paths);
#   2. a copy with one byte flipped is refused by the checksum, before anything is decrypted;
#   3. a wrong passphrase is refused and leaves no half-made database;
#   4. a restore never goes over a database that already exists.
# Exit 0 and "DRILL PASSED" only if all four hold.
#
# What this is NOT: a restore onto a clean MACHINE. It proves the backup is complete and decryptable and
# the restore procedure works, on the same host; it does not prove a bare machine can be rebuilt from the
# repository and a backup folder. Say so wherever the result is recorded.
set -euo pipefail
umask 077

: "${PG_CONTAINER:?set PG_CONTAINER to the source Postgres container}"
here="$(cd "$(dirname "$0")" && pwd)"
work="$(mktemp -d)"
tag="bkdrill-$$"
target="$tag-pg"
media_target=""
cleanup() {
  docker rm -f "$target" >/dev/null 2>&1 || true
  [ -n "$media_target" ] && docker volume rm "$media_target" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

export BACKUP_DIR="$work/backups"
export BACKUP_PASSPHRASE_FILE="$work/passphrase"
openssl rand -hex 32 >"$BACKUP_PASSPHRASE_FILE"
openssl rand -hex 32 >"$work/wrong-passphrase"
chmod 600 "$BACKUP_PASSPHRASE_FILE" "$work/wrong-passphrase"
fail() { echo "DRILL FAILED: $*" >&2; exit 1; }

echo "== 1. a backup of the running stack"
started=$(date +%s)
"$here/backup.sh"
backup_seconds=$(( $(date +%s) - started ))
dump="$(ls "$BACKUP_DIR"/db-*.dump.gpg | head -n1)"

echo "== 2. a fresh Postgres that shares nothing with it"
docker run -d --name "$target" -e POSTGRES_PASSWORD="$(openssl rand -hex 16)" postgres:16-alpine >/dev/null
for _ in $(seq 1 60); do
  docker exec "$target" pg_isready -U postgres >/dev/null 2>&1 && break
  sleep 1
done
docker exec "$target" pg_isready -U postgres >/dev/null || fail "the throwaway Postgres did not start"
if [ -n "${BACKUP_MEDIA_VOLUME:-}" ]; then
  media_target="$tag-media"
  docker volume create "$media_target" >/dev/null
fi

echo "== 3. restore, and check it"
started=$(date +%s)
"$here/restore.sh" "$dump" "$target" restore_check ${media_target:+"$media_target"} || fail "the good backup did not restore"
restore_seconds=$(( $(date +%s) - started ))

echo "== 4. a damaged copy must be refused"
cp "$dump" "$BACKUP_DIR/db-damaged.dump.gpg"
cp "${dump%.dump.gpg}.manifest.json" "$BACKUP_DIR/db-damaged.manifest.json"
python3 - "$BACKUP_DIR/db-damaged.dump.gpg" <<'PY'
import sys
path = sys.argv[1]
data = bytearray(open(path, "rb").read())
data[len(data) // 2] ^= 0xFF
open(path, "wb").write(data)
PY
if "$here/restore.sh" "$BACKUP_DIR/db-damaged.dump.gpg" "$target" damaged_check 2>&1 | tee "$work/damaged.txt"; then
  fail "a damaged backup was accepted"
fi
grep -q "checksum mismatch" "$work/damaged.txt" || fail "the damaged backup was refused, but not by the checksum"

echo "== 5. a wrong passphrase must be refused and leave nothing behind"
if BACKUP_PASSPHRASE_FILE="$work/wrong-passphrase" "$here/restore.sh" "$dump" "$target" wrong_key_check 2>&1 | tee "$work/wrongkey.txt"; then
  fail "a wrong passphrase was accepted"
fi
if docker exec "$target" psql -U postgres -d postgres -At -c "select datname from pg_database" | grep -q wrong_key_check; then
  fail "a failed restore left a half-made database behind"
fi

echo "== 6. a restore must never go over an existing database"
if "$here/restore.sh" "$dump" "$target" restore_check 2>&1 | tee "$work/exists.txt"; then
  fail "a restore went over an existing database"
fi
grep -q "already exists" "$work/exists.txt" || fail "the second restore was refused, but not for the right reason"

echo "DRILL PASSED: backup $backup_seconds s, restore and check $restore_seconds s, $(stat -c %s "$dump") bytes encrypted"
