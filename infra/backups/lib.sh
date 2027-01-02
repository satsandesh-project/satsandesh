# Shared by backup.sh, restore.sh and restore_drill.sh. Sourced, not run.

# Row count of every table in the public schema, as `name|count` lines (exact counts, not estimates).
ROW_COUNTS_SQL="select table_name, (xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I.%I', table_schema, table_name), false, true, '')))[1]::text::bigint
from information_schema.tables where table_schema = 'public' and table_type = 'BASE TABLE' order by 1"

check_passphrase_file() {
  local file="$1" mode
  [ -s "$file" ] || { echo "error: $file is missing or empty" >&2; exit 2; }
  mode="$(stat -c %a "$file")"
  case "$mode" in
    600|400) ;;
    *) echo "error: $file has mode $mode; it must be 600 or 400 (the passphrase guards every backup)" >&2; exit 2 ;;
  esac
}

# A backup folder inside the checkout would one day be committed; refuse it.
check_outside_repo() {
  local dir top
  dir="$(cd "$1" && pwd -P)"
  top="$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null || true)"
  if [ -n "$top" ]; then
    echo "error: $dir is inside the git checkout $top; use a folder outside it" >&2
    exit 2
  fi
}

# stdin -> gpg symmetric (AES-256, integrity-protected) -> the file named by $1. Uses a private GNUPGHOME
# (set by the caller) so it never touches the login's own ~/.gnupg.
encrypt_stdin() {
  gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-file "$BACKUP_PASSPHRASE_FILE" \
    --symmetric --cipher-algo AES256 --output "$1"
}

# gpg --decrypt of the file named by $1 to stdout. Fails (non-zero) on a wrong passphrase or damaged data.
decrypt_to_stdout() {
  gpg --batch --quiet --pinentry-mode loopback --passphrase-file "$BACKUP_PASSPHRASE_FILE" --decrypt "$1"
}

# "<number of files> <sha256 over every file's own sha256 and path>": equal for a backup's archive and for
# the volume restored from it means the same files with the same bytes at the same paths.
TREE_SUMS='find . -type f -print0 | sort -z | xargs -0 -r sha256sum'

digest_of_sums() {
  local count
  count="$(printf '%s' "$1" | grep -c . || true)"
  printf '%s %s\n' "$count" "$(printf '%s' "$1" | sha256sum | cut -d' ' -f1)"
}

# ...of a volume
volume_tree_digest() {
  local sums
  sums="$(docker run --rm -v "$1":/data:ro alpine:3 sh -c "cd /data && $TREE_SUMS")"
  digest_of_sums "$sums"
}

# ...of the tar stream on stdin, unpacked inside a container that is thrown away (it needs as much free
# disk, for that moment, as the files take)
tar_tree_digest() {
  local sums
  sums="$(docker run --rm -i alpine:3 sh -c "mkdir /x && tar -C /x -xf - && cd /x && $TREE_SUMS")"
  digest_of_sums "$sums"
}
