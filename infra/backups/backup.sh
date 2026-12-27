#!/usr/bin/env bash
# Encrypted backup of the SatSandesh database, and (if asked) the media volume.
#
#   BACKUP_DIR=/srv/satsandesh-backups \
#   BACKUP_PASSPHRASE_FILE=/srv/satsandesh-backups/.passphrase \
#   [PG_CONTAINER=<name>] [BACKUP_MEDIA_VOLUME=<volume>] [BACKUP_RETENTION_DAYS=30] \
#     infra/backups/backup.sh
#
# What it writes, in BACKUP_DIR (a folder OUTSIDE the git checkout; the script refuses one inside it):
#   db-<UTC time>.dump.gpg        pg_dump (custom format) encrypted with gpg (AES-256, with an integrity check)
#   db-<UTC time>.manifest.json   NO personal data: the time, the Alembic revision, a row count per table,
#                                 and the SHA-256 of each encrypted file (restore.sh checks it first)
#   media-<UTC time>.tar.gpg      only when BACKUP_MEDIA_VOLUME is set: the media volume, encrypted
# Then it deletes this script's files older than BACKUP_RETENTION_DAYS (30 by default).
#
# Why media is OFF unless you set it: voice originals are purged after 30 days (MEDIA_RETENTION_DAYS) for
# the people's sake, and a backup keeps a copy for as long as it is kept: a note purged on day 30 can sit in
# a day-29 backup until day 59. Without media, a restored database has voice-note rows whose files are not
# there, and GET /media/<id> answers 500 ("row exists but its bytes are missing") until they are put back.
# Which of the two to accept is a decision (docs/security-checklist.md B1), not a default.
#
# Needs: docker (the dump runs INSIDE the Postgres container, so the host needs no pg_dump), gpg, python3,
# sha256sum. The passphrase never appears on a command line or in the environment.
set -euo pipefail
umask 077

: "${BACKUP_DIR:?set BACKUP_DIR to a folder outside the git checkout}"
: "${BACKUP_PASSPHRASE_FILE:?set BACKUP_PASSPHRASE_FILE to a file (mode 600) holding the passphrase}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"
MEDIA_VOLUME="${BACKUP_MEDIA_VOLUME:-}"
PG_CONTAINER="${PG_CONTAINER:-$(docker compose ps -q postgres 2>/dev/null | head -n1)}"
: "${PG_CONTAINER:?no Postgres container: run from the compose folder or set PG_CONTAINER}"

here="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=infra/backups/lib.sh
. "$here/lib.sh"

check_passphrase_file "$BACKUP_PASSPHRASE_FILE"
mkdir -p "$BACKUP_DIR"
check_outside_repo "$BACKUP_DIR"
export GNUPGHOME
GNUPGHOME="$(mktemp -d)"
trap 'rm -rf "$GNUPGHOME"' EXIT

ts="$(date -u +%Y%m%dT%H%M%SZ)"
user="$(docker exec "$PG_CONTAINER" printenv POSTGRES_USER)"
db="$(docker exec "$PG_CONTAINER" printenv POSTGRES_DB)"
dump="$BACKUP_DIR/db-$ts.dump.gpg"
manifest="$BACKUP_DIR/db-$ts.manifest.json"

# The manifest must describe the files it sits beside, on a stack that goes on being written to. So one
# read-only transaction holds a snapshot: pg_dump reads THAT snapshot and the rows are counted inside it.
coproc SNAPSHOT {
  docker exec -i "$PG_CONTAINER" psql -U "$user" -d "$db" -X -At -q -F '|' -v ON_ERROR_STOP=1
}
snapshot_pid=$SNAPSHOT_PID

ask() {  # run one statement in that session; the rows are left in $answer
  local line
  printf '%s;\nselect %s;\n' "$1" "'--end--'" >&"${SNAPSHOT[1]}"
  answer=""
  while IFS= read -r -t 120 line <&"${SNAPSHOT[0]}"; do
    if [ "$line" = "--end--" ]; then
      answer="${answer%$'\n'}"
      return 0
    fi
    answer+="$line"$'\n'
  done
  echo "error: the database stopped answering" >&2
  return 1
}

# the session sits idle while pg_dump runs: no timeout may end it
ask "set idle_in_transaction_session_timeout = 0"
ask "set statement_timeout = 0"
ask "begin transaction isolation level repeatable read, read only"
ask "select pg_export_snapshot()"
snapshot="$answer"

echo "backup: dumping database '$db' from container $PG_CONTAINER"
docker exec "$PG_CONTAINER" pg_dump -U "$user" -d "$db" --format=custom --no-owner --no-privileges \
  --snapshot="$snapshot" | encrypt_stdin "$dump.partial"
mv "$dump.partial" "$dump"

ask "$ROW_COUNTS_SQL"
counts="$answer"
revision=""
ask "select to_regclass('public.alembic_version') is not null"
if [ "$answer" = "t" ]; then
  ask "select version_num from alembic_version limit 1"
  revision="$answer"
fi
ask "commit"
printf '\\q\n' >&"${SNAPSHOT[1]}"
wait "$snapshot_pid"

media_file=""
media_tree=""
media_files=0
if [ -n "$MEDIA_VOLUME" ]; then
  media_file="$BACKUP_DIR/media-$ts.tar.gpg"
  echo "backup: archiving media volume '$MEDIA_VOLUME'"
  docker run --rm -v "$MEDIA_VOLUME":/data:ro alpine:3 tar -C /data -cf - . | encrypt_stdin "$media_file.partial"
  mv "$media_file.partial" "$media_file"
  # from the archive, not the volume: a file uploaded since is not in this backup
  tree="$(decrypt_to_stdout "$media_file" | tar_tree_digest)"
  read -r media_files media_tree <<<"$tree"
fi

COUNTS="$counts" REVISION="$revision" DB="$db" DUMP="$dump" MEDIA="$media_file" MEDIA_TREE="$media_tree" \
MEDIA_FILES="$media_files" RETENTION="$RETENTION_DAYS" TS="$ts" python3 - >"$manifest" <<'PY'
import hashlib, json, os


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


tables = {}
for line in os.environ["COUNTS"].splitlines():
    if "|" in line:
        name, count = line.rsplit("|", 1)
        tables[name] = int(count)
dump, media = os.environ["DUMP"], os.environ["MEDIA"]
out = {
    "created_at_utc": os.environ["TS"],
    "database": os.environ["DB"],
    "alembic_revision": os.environ["REVISION"],
    "tables": tables,
    "dump_file": os.path.basename(dump),
    "dump_sha256": digest(dump),
    "dump_bytes": os.path.getsize(dump),
    "includes_media": bool(media),
    "retention_days": int(os.environ["RETENTION"]),
}
if media:
    out.update(
        media_file=os.path.basename(media),
        media_sha256=digest(media),
        media_bytes=os.path.getsize(media),
        media_files=int(os.environ["MEDIA_FILES"]),
        media_tree_sha256=os.environ["MEDIA_TREE"],
    )
print(json.dumps(out, indent=1, sort_keys=True))
PY

pruned="$(find "$BACKUP_DIR" -maxdepth 1 -type f \( -name 'db-*' -o -name 'media-*' \) -mtime +"$RETENTION_DAYS" -print -delete | wc -l)"
echo "backup: wrote $(basename "$dump") ($(stat -c %s "$dump") bytes)${media_file:+ and $(basename "$media_file")} and its manifest"
echo "backup: deleted $pruned file(s) older than $RETENTION_DAYS days"
