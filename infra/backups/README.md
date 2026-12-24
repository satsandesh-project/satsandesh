# infra/backups/

**Owner:** M2 (Platform & backbone). Status: scripts written and drilled once (`DRILL_2026-12-24.md`); **not yet
scheduled anywhere** and **not yet restored onto a clean machine**.

| File | What it does |
|---|---|
| `backup.sh` | `pg_dump` inside the Postgres container, encrypted with gpg (AES-256, integrity-checked), a manifest (row counts, Alembic revision, SHA-256s, no personal data), prunes files older than `BACKUP_RETENTION_DAYS` (30). With `BACKUP_MEDIA_VOLUME` also the media volume. |
| `restore.sh` | Restores one backup into a **new** database (never over an existing one) and refuses to say OK unless the checksum, `pg_restore`, every table's row count and the Alembic revision all match (and, with media, every file's bytes and path). |
| `restore_drill.sh` | Backs up a running stack, restores into a fresh container, then proves a damaged file, a wrong passphrase and an existing database are each refused. Removes everything it made. |

```
BACKUP_DIR=/srv/satsandesh-backups BACKUP_PASSPHRASE_FILE=/srv/satsandesh-backups/.passphrase infra/backups/backup.sh
PG_CONTAINER=<postgres container> [BACKUP_MEDIA_VOLUME=<volume>] infra/backups/restore_drill.sh
```

Nightly, from cron on the host that runs the stack (**not installed anywhere yet**):
`15 2 * * * cd /path/to/stack && BACKUP_DIR=... BACKUP_PASSPHRASE_FILE=... infra/backups/backup.sh >>/var/log/satsandesh-backup.log 2>&1`

The backup folder must be **outside** the git checkout (the script refuses one inside it) and the passphrase file
mode 600 (it refuses looser). Keep the passphrase somewhere that is not the same disk: a backup you cannot
decrypt is no backup, and a passphrase on the same disk is no protection.

## Decisions this needs from people (docs/security-checklist.md B1)

1. **Voice originals and backups.** Originals are purged after 30 days for the elders' sake. With media in the
   backup, a note purged on day 30 can sit in a day-29 backup until day 59. Without media in the backup, a
   restored database has voice-note rows whose files are missing, and `GET /media/<id>` answers 500 until they
   are put back. Default here: **media off**; turn it on with `BACKUP_MEDIA_VOLUME` if "zero data loss" matters
   more than the 30-day promise, and say so in the consent text.
2. **How long to keep backups** (default 30 days) and **where** (not on the stack's own disk).
3. **Who holds the passphrase** and how it is rotated (`infra/deploy/ROTATING_SECRETS.md` does not cover it yet).

Do not commit real dumps or media here: `.gitignore` covers `*.dump` and `*.sql`, and the scripts write elsewhere.
