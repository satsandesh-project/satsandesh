# Draft for Veerendra: announcement status, recall, preview, schedule and urgent send

*Not posted. For Sainathan to send. Gateway facts read on `main` at c6b6b2b, 2026-12-29.*

The Admin Console can now write an announcement, choose circles and reuse saved wording. The rest
needs the gateway and contracts, so it is yours. In order of urgency:

1. **Say whether it went out** (today the console can say "Sent" when it was not).
2. **Recall** an announcement.
3. **Preview** the translations and audio.
4. **Schedule** it.
5. **Urgent:** get through quiet hours.

Each is a separate PR and useful alone.

## 1. Did it go out?

**Today.** `POST /admin/announcements` answers 201 with ids only. With `PIPELINE_ENABLED` (the
default in `docker-compose.ai.yml`) each message goes through moderation, so it can be `held`
(a NUDGE on a circle message is held too) or `blocked`, and it stays `pending` while the AI
works or retries. The console shows "Sent" and "Sent recently" all the same.

**Ask.** `GET /admin/announcements?limit=` (admin): newest first, one row per message:
`message_id`, `circle_id`, `text`, `status`, `pipeline_state`, `created_at`, and
`delivered_count` / `member_count` from `message_deliveries`. No migration.

## 2. Recall

**Today.** Announcements are sent with no undo window, and `DELETE /messages/{id}` only cancels
the author's own `pending` message.

**Ask.** `POST /admin/announcements/{message_id}/retract` `{reason}` (admin, any admin's
announcement; calling it twice is harmless).

- **Keep the row.** `messages.retracted_at`, `retracted_by` (migration), reason in the audit log
  (`announcement.retract`). Nothing is deleted.
- **If still `pending` or `held`:** it must never go out. That includes the pipeline finishing
  later and a moderator pressing release.
- **If already out:** recipients get no text or audio from sync or the media routes, only "This
  announcement was withdrawn". The author and moderators can still read it.
- **Telling phones:** `message.status` with a new status `retracted` to those online. Sync reads
  only ids after `since_id`, so phones that already have it also need something like
  `SyncBatch.retracted_ids`. The elder app needs to draw the notice (M1's).
- **Honest limit:** a push already on a lock screen, or words already heard, cannot be taken
  back. The console will say so before asking to confirm.

## 3. Preview

**Ask.** `POST /admin/announcements/preview` `{text, source_lang?}` (admin). Runs pivot, moderate
and render, and returns the English pivot, each language's text (and audio where render returns
it) and the moderation verdict. **Creates no message**, delivers nothing.

It uses the same AI services as real messages on a small host, so please give it its own rate
limit. When the AI is down it should say so, not return the original as if translated.

## 4. Schedule

**Ask.**

- `send_at` (optional, with timezone, in the future) on `POST /admin/announcements`.
- `GET /admin/announcements/scheduled`, and `DELETE /admin/announcements/scheduled/{id}` which
  marks it cancelled and keeps the row. Audit: `announcement.schedule`, `announcement.cancel`.
- A `scheduled_announcements` table, and a job with `next_attempt_at = send_at`
  (`enqueue_job` already takes it).
- **Create the messages when the time comes, not before.** Ids are time-ordered and sync reads
  after the last one seen, so an early id would be skipped by phones.
- It should survive a restart and send once. If the gateway was down at the time, please do not
  send hours late without saying: mark it `missed` past a grace period (15 minutes?).
- It depends on `JOB_WORKER_ENABLED`; refuse to schedule when the worker is off.

## 5. Urgent: through quiet hours

**Today.** `maybe_push_for_message` skips anyone in quiet hours. The push is dropped, not sent
later, and there is no override.

**Ask.** `urgent: bool` with a required `urgent_reason` on the announcement; it skips the
quiet-hours check, is kept on the message and in the audit log. Superadmin only once that role
exists. It should be rare: a limit such as 2 a day is worth having. It does **not** skip
moderation.

Whether anything at all should wake elders at night is the satsang's decision, not ours. Please
hold this one until they say yes.

## Contract

Contract, mock and migration together for each, at the next free version (open PRs already claim
up to 0.36.0). The console will add each control once its route is in the mock.

## Questions

1. Should an admin's announcement skip moderation, or stay checked and just show "held"? I would
   keep it checked: translation can change meaning, and section 1 makes a hold visible.
2. Is editing needed, or is "recall and send again" enough? I would do the second.
