#!/usr/bin/env bash
# Restore one backup made by backup.sh into a Postgres container, and CHECK it.
#
#   BACKUP_PASSPHRASE_FILE=<file> infra/backups/restore.sh <db-TIME.dump.gpg> <target-postgres-container> \
#       [<new database name>] [<empty volume to restore the media into>]
#
# The target database must not exist yet: this creates it, so a restore can never overwrite a live one. The
# script refuses to say "restored" unless: the encrypted file's SHA-256 matches its manifest (before any
# decryption), pg_restore finishes with no error, every table's row count equals the count taken at backup
# time, and the Alembic revision matches. A wrong passphrase or a damaged file fails and leaves nothing behind.
set -euo pipefail
umask 077

dump="${1:?usage: restore.sh <db-TIME.dump.gpg> <target-postgres-container> [database] [media-volume]}"
target="${2:?name the Postgres container to restore into}"
newdb="${3:-restore_check}"
media_volume="${4:-}"
: "${BACKUP_PASSPHRASE_FILE:?set BACKUP_PASSPHRASE_FILE}"

here="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=infra/backups/lib.sh
. "$here/lib.sh"
check_passphrase_file "$BACKUP_PASSPHRASE_FILE"
export GNUPGHOME
GNUPGHOME="$(mktemp -d)"
trap 'rm -rf "$GNUPGHOME"' EXIT

manifest="${dump%.dump.gpg}.manifest.json"
[ -f "$dump" ] && [ -f "$manifest" ] || { echo "FAIL: $dump or its manifest is missing" >&2; exit 1; }

jget() { python3 -c "import json,sys; d=json.load(open(sys.argv[1])); v=d.get(sys.argv[2], ''); print(v if not isinstance(v, (dict, list)) else json.dumps(v))" "$manifest" "$1"; }

want_sha="$(jget dump_sha256)"
have_sha="$(sha256sum "$dump" | cut -d' ' -f1)"
if [ "$want_sha" != "$have_sha" ]; then
  echo "FAIL: checksum mismatch: the file is not the one that was backed up (damaged or altered)" >&2
  exit 1
fi
echo "ok: the encrypted file matches its manifest"

user="$(docker exec "$target" printenv POSTGRES_USER 2>/dev/null || true)"
user="${user:-postgres}"  # the image's default when POSTGRES_USER was not set
if docker exec "$target" psql -U "$user" -d postgres -At -c "select 1 from pg_database where datname = '$newdb'" | grep -q 1; then
  echo "FAIL: database '$newdb' already exists in $target; this script never restores over a database" >&2
  exit 1
fi
docker exec "$target" createdb -U "$user" "$newdb"
cleanup_db() { docker exec "$target" dropdb -U "$user" --if-exists --force "$newdb" >/dev/null 2>&1 || true; }

if ! decrypt_to_stdout "$dump" | docker exec -i "$target" pg_restore -U "$user" -d "$newdb" --no-owner --exit-on-error; then
  echo "FAIL: the decrypt or the restore failed (wrong passphrase, or a damaged dump); the half-made database was removed" >&2
  cleanup_db
  exit 1
fi
echo "ok: pg_restore finished with no error"

status=0
restored="$(docker exec "$target" psql -U "$user" -d "$newdb" -At -F '|' -c "$ROW_COUNTS_SQL")"
RESTORED="$restored" MANIFEST="$manifest" python3 - <<'PY' || status=1
import json, os

want = json.load(open(os.environ["MANIFEST"]))["tables"]
have = {}
for line in os.environ["RESTORED"].splitlines():
    if "|" in line:
        name, count = line.rsplit("|", 1)
        have[name] = int(count)
bad = [(t, want.get(t), have.get(t)) for t in sorted(set(want) | set(have)) if want.get(t) != have.get(t)]
print(f"{'FAIL' if bad else 'ok'}: row counts: {len(want)} tables at backup, {len(have)} restored, {len(bad)} different")
for t, w, h in bad:
    print(f"  {t}: backup {w}, restored {h}")
raise SystemExit(1 if bad else 0)
PY

want_rev="$(jget alembic_revision)"
have_rev="$(docker exec "$target" psql -U "$user" -d "$newdb" -At -c "select coalesce((select version_num from alembic_version limit 1), '')" 2>/dev/null || true)"
if [ "$want_rev" = "$have_rev" ]; then
  echo "ok: Alembic revision ${have_rev:-<none>} matches"
else
  echo "FAIL: Alembic revision: backup '$want_rev', restored '$have_rev'"
  status=1
fi

if [ -n "$media_volume" ]; then
  base="$(basename "$dump" .dump.gpg)"
  media="$(dirname "$dump")/media-${base#db-}.tar.gpg"
  [ -f "$media" ] || { echo "FAIL: no media archive next to the dump ($media)"; status=1; }
  if [ -f "$media" ]; then
    want_media="$(jget media_sha256)"
    if [ "$(sha256sum "$media" | cut -d' ' -f1)" != "$want_media" ]; then
      echo "FAIL: the media archive's checksum does not match its manifest"
      status=1
    else
      decrypt_to_stdout "$media" | docker run --rm -i -v "$media_volume":/data alpine:3 tar -C /data -xf -
      read -r n tree < <(volume_tree_digest "$media_volume")
      if [ "$n" = "$(jget media_files)" ] && [ "$tree" = "$(jget media_tree_sha256)" ]; then
        echo "ok: media: $n files, identical bytes and paths"
      else
        echo "FAIL: media: $n files restored; the files or their bytes differ from the backup"
        status=1
      fi
    fi
  fi
fi

if [ "$status" -eq 0 ]; then
  echo "RESTORE OK: $(basename "$dump") into database '$newdb' on $target"
else
  echo "RESTORE FAILED: $(basename "$dump")" >&2
fi
exit "$status"
