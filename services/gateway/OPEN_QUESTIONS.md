# Open questions — services/gateway/

Things this week's media-store/job-queue/retention work either guessed at
or deliberately deferred, because they depend on a decision this repo
hasn't actually made yet, not on anything left to build. Mirrors the
format of `contracts/chat/OPEN_QUESTIONS.md` and
`services/ai/OPEN_QUESTIONS.md`.

1. **The format/transcode decision has never actually been made — only
   reserved.** `contracts/chat/DECISIONS.md` #14/#15 leave room for "a
   backend may transcode before persisting," but
   `app/media_storage.py`/`app/media.py` do not transcode anything today
   — whatever format a client uploads (`webm_opus`, `ogg_opus`,
   `wav_pcm16`, `mp3`) is exactly what gets stored and served back. Nobody
   has decided whether the pilot needs a single canonical storage format
   (smaller, more uniform, but a real transcode step and dependency) or
   whether "store whatever arrived" is fine at this scale. This matters
   now specifically because of open question #2 below — M3/M4 own that
   call, not M2.

2. **`contracts/ai/common.py`'s `AudioFormat` doesn't cover every format
   `contracts/chat/`'s media contract allows.** `webm_opus` is a valid
   upload format (`app/db/models.py::MediaObject`'s own CHECK constraint)
   but has no matching value in `contracts/ai/common.py`'s `AudioFormat`
   enum — found while wiring `app/jobs.py`'s `transcribe_media` handler
   (Step 2). A `webm_opus` upload's transcription job fails loudly
   (`PermanentJobError` → dead after one attempt) rather than silently
   mislabeling the format. Not fixed here: `contracts/ai/` is out of
   scope, and the actual fix (add the missing enum value, or pick a real
   transcode step per #1) is a cross-package, cross-lane decision (M3's).
   **Week 7 stopgap, off by default:** `AI_ACCEPT_WEBM_AS_OGG_OPUS=true`
   labels WebM/Opus as `ogg_opus` in the AI request
   (`app/ai_audio.py`). ffmpeg sniffs the container from the bytes, and a
   real WebM/Opus file decoded with the ASR service's exact command (host
   ffmpeg 4.2.7; not Chrome `MediaRecorder` output, and the service itself
   was not run), so it should work — but it is a mislabel in the request,
   which is why it is an explicit opt-in and not the default.

3. **What the job queue does NOT do.** Worth being explicit, since none
   of this is visible from the code alone:
   - **Not multi-process.** One worker loop per gateway process
     (`app/jobs.py::run_worker_loop`), started from that process's own
     `app/main.py` lifespan. Running two gateway replicas gives two
     independent workers polling the same table, which is safe (the
     claiming `UPDATE` is race-safe — see `app/db/models.py`'s `Job`
     docstring) but uncoordinated; there's no shared view of "how many
     workers are currently running."
   - **Not scheduled/recurring.** `claim_next_job` only ever picks up a
     row that already exists with `status='queued'`. Nothing re-enqueues
     a job automatically on a timer — that's why `app/retention.py`'s
     sweep is its **own** separate loop with its own timer
     (`MEDIA_RETENTION_SWEEP_INTERVAL_SECONDS`), not a recurring queue
     job. If a future feature needs "run X every N minutes," it needs the
     same kind of dedicated loop, not this queue.
   - **Not priority-ordered.** `claim_next_job` orders strictly by
     `next_attempt_at`, then `created_at` — first due, first claimed.
     There's no way to say "this job type matters more."
   - **Lease renewal and process identity -- fixed (hardening pass).**
     These were open limits when the queue first merged and are closed
     now: a heartbeat renews a running job's lease every lease/3 seconds
     (`app/db/repository.py::extend_job_lease`, driven from
     `app/jobs.py`), so a job longer than `JOB_LEASE_SECONDS` is no
     longer handed to a second worker mid-flight; `complete_job` /
     `fail_job` / `extend_job_lease` only act for the worker that still
     holds the job, so a slow worker's late result can't overwrite the
     worker that reclaimed it; and `worker_id()` is
     `gateway-<pid>-<random 8 hex>`, unique per process incarnation (the
     bare pid was `1` in every fresh container). Still true: the lease
     should be a comfortable multiple of the heartbeat interval, and a
     process that is suspended for a whole lease still loses its job
     (correctly -- the other worker's result stands).
   - **MEASURED (Week 8): the one worker IS the capacity limit.** Ten notes sent at once
     are ten queued `process_message` jobs worked one at a time (`max running = 1` in all 18 depth
     runs); the last note waits for nine. Ten Hindi notes: p50 32 s, worst 62 s; ten Telugu
     notes: worst 61 to 441 s depending on the run (the ASR's cost per Telugu note ranged 6 to
     60 s). The heartbeat held on every long job (never closer than 40 s to expiry on a 60 s
     lease). Contention **between** workers was not tested. Numbers and limits:
     `infra/ai/README.md` "Ten notes at once".
   - **Permanent vs. transient failures.** A handler can raise
     `PermanentJobError` to land a job in `dead` after one attempt
     (no format mapping, a 4xx from the AI service); anything else is
     retried with backoff up to `JOB_MAX_ATTEMPTS`, which is now actually
     honored when a job is enqueued.

4. **Disk estimate for the 30-elder pilot — and where it's grounded, not
   guessed.** ~100KB per 30-second Opus voice note is itself an
   *estimate*, not a measurement — nobody has real elder-recorded audio
   to size yet. On that basis, with the new 30-day retention actually
   enforced (`MEDIA_RETENTION_DAYS`, `app/retention.py`), storage should
   plateau rather than grow unbounded, at roughly:
   - Light use (3 notes/elder/day): ~880MB/day → ~26GB steady-state
   - Heavy use (15 notes/elder/day): ~4.4GB/day → ~130GB steady-state

   Checked directly against the shared server (10.110.11.31,
   2026-09-23): `df -h /` shows 703GB free out of 1.8TB, with 1008GB
   already used. That headroom is **shared** across at least four
   teammates' own deployments/experiments on the same box (`~satsandesh`
   has `guna_sai/`, `kshitiz/`, `Sainathan_V/`, and `veerendra/`
   subdirectories), not reserved for media — so "even the heavy case
   fits" is true in isolation but doesn't account for what else is
   growing on this host. Worth someone measuring real note sizes and
   real per-elder usage once the pilot actually starts, rather than
   trusting either estimate above.

5. **`app/undo.py` is still the in-memory `dict[str, asyncio.Task]`
   pattern** this week's job queue was explicitly built to demonstrate
   the alternative to -- see that file's own docstring. What changed in
   the hardening pass: a restart no longer strands a message. At startup
   `app/recovery.py::recover_pending_fan_outs` re-schedules delivery for
   every message still `pending` (immediately if its undo window already
   elapsed, otherwise after only the time left); it is safe to run twice
   or from two processes because `fan_out_message` only acts on a
   `pending` message through an atomic status transition. What is still
   true: `app/undo.py` itself is unchanged and per-process (an undo
   request that lands on a different gateway process than the one that
   scheduled the delivery can't cancel that process's task -- the DB
   status check still prevents a double or post-undo delivery, but the
   task keeps sleeping), and moving the undo window onto the `jobs` table
   so it needs no recovery at all would mean rewriting that module and
   how `DELETE /messages/{id}` cancels -- a bigger change to code another
   member wrote, left as the proper follow-up.

6. **Swept media and message history don't currently interact, because
   nothing does yet.** `messages.original_media_ref` is still a plain
   text URI column, unrelated to `media_objects` (`app/db/models.py`'s
   `MediaObject` docstring says so directly — this hasn't changed this
   week). So today, sweeping a `media_objects` row has no visible effect
   on message history at all; the only real behavior change is that
   `GET /media/{id}` starts 404ing for that id. Once a message's
   `media_ref` really does point at a `media_objects` row (later work),
   whoever wires that up will need to decide what a message referencing
   swept audio should look like in the message list itself, not just at
   the fetch endpoint — this week's sweeper doesn't touch that, because
   the connection it would need doesn't exist yet.

7. **The `transcribe_media` upload job still only logs its transcript —
   but the orchestrator now has somewhere to put one.** Week 7 Phase 4
   added `messages.transcript` / `transcript_language`, `pivot_text_en`
   writers and the `message_renderings` table (`app/db/renderings.py`); the
   Week 6 `transcribe_media` job (opt-in, `TRANSCRIBE_ON_UPLOAD_ENABLED`) is
   untouched and still logs. It is keyed to a media object, not a message,
   so it cannot store a transcript on one; the Week 7 orchestrator job, which
   runs per message, supersedes it.

8. **`AI_SERVICE_URL` defaults to `http://ai-services:8001`** — the
   hostname `docker-compose.yml`'s existing `ai-services` service already
   uses, on the assumption that whatever eventually runs there (the real
   mock, or the real service) will keep that name. Today that service is
   still the Week-1 health-check-only skeleton at the repo root
   (`ai-services/main.py`), not `services/ai/mock/app.py` — the Step 2
   proof ran `services/ai/mock/app.py` manually in its own container
   rather than through `docker-compose.yml`, specifically to avoid
   permanently rewiring shared infra for a proof. Whether
   `services/ai/mock/` should replace or run alongside the root
   `ai-services/` skeleton in `docker-compose.yml` is a call for whoever
   owns that integration (Week 7's orchestrator work), not decided here.

9. **`find_expired_media` sweeps by age alone — no moderation-status
   awareness — and that needs to be on record before the sweeper runs on
   staging.** `app/db/repository.py::find_expired_media` selects every
   `MediaObject` older than `MEDIA_RETENTION_DAYS` and `delete_media_object`
   hard-deletes it; today that's fine, because no moderation state exists
   to protect. But #65 (a HOLD/BLOCK appeal flow, also a ~30-day window)
   will change that: once it lands, this sweeper as written could delete
   the exact evidence an appeal needs, potentially while that appeal is
   still open. Flagged by @sainathanv in review of this PR — not fixed
   here, since the `moderation_events` table (#65) doesn't exist yet and
   there's nothing to filter on. Three ways this could go once #65 lands,
   in the order he ranked them: (a) exempt any media object with an
   open/unresolved moderation status from the sweep; (b) tombstone instead
   of hard-delete, so a swept id fails closed with a distinguishable reason
   instead of a plain 404 indistinguishable from "never existed" (see #6
   above); or (c) explicitly decide the window overlap is acceptable and
   the two systems don't need to coordinate. @sainathanv said he'll own
   resolving this when he builds the moderation console — this item exists
   so the collision is documented before the sweeper is live on staging,
   not to pre-empt that design.

   **DECIDED (Week 8): option (a), for `held` only.** `moderation_events` and the moderator console
   exist now, so the collision is real, not hypothetical. `find_expired_media` skips any media
   carried by a `held`, not-deleted message, as the voice note itself or as a rendering's audio,
   however old it is; protection ends when the message leaves `held` (tests:
   `tests/test_retention_held.py`, with a sabotage check). Consequences and what is NOT decided:
   1. **`blocked` is not protected.** A block is a ruling; whether blocked audio should outlive 30
      days for an appeal (appeals are Week 9, #65) is a retention and privacy policy decision for
      people, not for a query. One line (`_UNRESOLVED_STATUSES` in `app/db/repository.py`).
   2. **Held audio is kept until a human rules: there is no upper bound.** A held message nobody
      opens keeps an elder's voice indefinitely. With the stuck-pipeline watchdog (#20) now
      sending stuck messages to the same queue, that is more likely, not less. A maximum (say 90
      days, then ...what?) is a policy call.
   3. **The clock is the media's own age, not time since release.** A message held for more than
      30 days and then released has audio that is eligible for the very next sweep: its recipients
      may lose the audio within the hour (the text stays). The test
      `test_once_a_held_message_is_released_its_old_audio_is_swept_again` pins this as the current
      behaviour; if a released message's audio should get a fresh 30 days, that needs a clock that
      restarts on release (a column or the event's timestamp), and a decision to do it.
   4. Option (b), a tombstone so a swept id is distinguishable from a missing one, is still not
      built (#6).

10. **Who may download a voice note, beyond the author and delivered
    recipients.** `GET /media/{id}` now allows only the author, or a
    recipient of a message carrying the media whose status is `sent` or
    `delivered` and that isn't deleted (a DM's target user, or a circle's
    members); everyone else gets the same 404 as a missing id. That is
    deliberately the narrowest rule that lets the app work today. Week 7's
    moderator console will need moderators/admins to hear a `held` message
    they are reviewing -- a role-based allowance to add when that lands,
    not before: until then a held message's audio is unreachable by
    anyone but its author.

11. **The real ASR cannot open `media:<id>` — how the AI services read
    audio is undecided.** Found in Week 7 by reading `services/ai/`:
    both ASR services resolve `AudioRef.uri` as a local path or `file://`
    URI (`_resolve_local_path`), and render returns a `file://` path on its
    own disk. The gateway's Week 6 transcribe handler sent `media:<id>`,
    which the mock accepts (it never opens the file) and the real service
    would reject with 422 for every note. `app/ai_audio.py` now builds a
    `file://` URI when `AI_AUDIO_MOUNT_ROOT` is set (the ASR container mounts
    the media volume there) and keeps `media:<id>` when it is not. That is
    one of two resolutions; the other is a contract change (the AI services
    fetch bytes over HTTP, or `AudioRef` carries a fetchable URL) — M3's
    call. **Provisional:** the shared-volume path works on one host and
    would not survive the AI services moving to another machine or to
    object storage.

12. **The mock and the real AI services disagree in ways a client of both
    must survive.** (a) The mock injects every `ErrorCode` as a 422,
    including the transient ones (`TIMEOUT`, `OUT_OF_MEMORY`), where a real
    service answers 5xx/503 — `app/ai_client.py` therefore classifies by
    error code as well as status. (b) The mock's NUDGE notice is Telugu
    (`nudge_language: te`); the real moderation service's notices are
    always English masters (`nudge_language: en`), so nothing may assume the
    notice is already in the sender's language. (c) No real service
    registers an exception handler: a schema-invalid body is FastAPI's
    default `{"detail": [...]}` 422 (not a `PipelineError`), and an
    unexpected exception is a bare 500 — both handled, both worth M3/M4
    knowing about. Not fixed here: `services/ai/` is out of scope.

13. **`moderation_events` is append-only by trigger, not by privilege.**
    `docs/security-checklist.md` B5 asks for the application's DB role to hold
    INSERT/SELECT on this table and nothing else. Today the app connects as
    the database owner (`POSTGRES_USER`), so a GRANT/REVOKE would not bind it,
    and the owner can drop the trigger. The trigger (`c696e9f74472`) stops
    application bugs and accidental statements and is tested; it is not a
    defence against someone with the owner's credentials. The real fix is a
    separate low-privilege app role -- an infra change (`db/init/`, compose
    env), not done here. Also: the one purge path
    (`SET LOCAL app.allow_audit_purge = 'on'`) is for erasure on request;
    nothing calls it yet outside test cleanup, and who may invoke it is
    undecided.

14. **Who may open a held message's audio is a global-role rule only.**
    `user_can_fetch_media` lets `users.role` in (`moderator`, `admin`) fetch
    the audio of a `held` or `blocked` message. A circle-level moderator
    (`memberships.role`) is not covered, and neither is a moderator
    re-reviewing a message that was already `sent`. Matches the console as
    M4's contract describes it (one global queue); say so if circle
    moderators are meant to review their own circle. #9 (retention sweeps a
    held message's audio at 30 days) is still open and is now the more
    pressing of the two: a held message can outlive its audio.

15. **Rendering audio has no producer yet, and its owner/retention are
    choices worth confirming.** `message_renderings.audio_media_object_id`
    points at a `media_objects` row; nothing creates those rows yet. The
    render service returns a `file://` path on its own disk, so the
    orchestrator (Phase 5/7) must ingest those bytes into the media store.
    Assumed: the row is owned by the **message's author** (`author_id` is
    NOT NULL and gates the author's own access), and it is swept by the
    same 30-day retention as any media object -- after which the rendering
    keeps its text and loses its audio (`FK ... SET NULL`, tested). A
    translated note's audio vanishing at 30 days while its message stays is
    consistent with the original's, but say if renderings should be kept
    longer or re-synthesized on demand. Also: only a message's *original*
    audio is open to a moderator (#14), not its renderings'.

    **UPDATE (Week 8):** the producer exists (the pipeline ingests render audio, owned by the message's
    author, as assumed above) and the sweep treats it like any media with one exception: a rendering's
    audio is kept while its message is `held` (#9). Everything else here is unchanged and still a
    choice for people: renderings follow the same 30-day window as the original, and (#9, point 3) a
    long-held message that is then released can lose both within an hour.

16. **Transcript and renderings are hidden until a message is `sent`, even
    from its author.** Stored while `pending` (the pipeline runs inside the
    undo window) but exposed on the wire only once the message is out
    (`message_to_out`), so a held or pending message leaks neither a
    translation nor a transcript. The sender therefore sees no transcript of
    their own voice note until it is delivered. If the sender should be able
    to read the transcript while pending (to check ASR before the undo window
    closes), that is a UX call for M1 and a one-line change here.

17. **A classifier NUDGE delivers — an assumption about M4's policy.** The
    chat contract leaves the action -> status mapping open ("the gateway's,
    not either enum's"). The orchestrator maps ALLOW and NUDGE to delivery,
    HOLD to `held`, BLOCK to `blocked`; `PIPELINE_NUDGE_DELIVERS=false` holds
    nudged messages instead. Say so if a NUDGE should mean something else
    (hold until the sender acknowledges, say) -- the setting is the whole
    change.

    **ANSWERED by M4 (contract 0.6.0, `ModerationAction`) and built (Week 8).** NUDGE is "not
    delivered to a circle"; in a 1:1 it delivers until the organisation decides otherwise
    (workshop knob 1, default "circles only"). `PIPELINE_NUDGE_DELIVERS` now governs 1:1 only; a
    circle NUDGE never delivers. **A choice to confirm with M4:** there is no "nudged" status, so
    an undelivered NUDGE is `held`, which puts it in the moderator queue (recorded as the
    classifier's NUDGE, not rewritten to HOLD). If NUDGEs to circles should NOT take a moderator's
    time (the sender gets the private notice and that is all), that needs a status or a flag that
    keeps them out of the queue; the gateway has neither.

18. **The sender's notice has no wire surface.** For a non-ALLOW verdict the
    orchestrator translates the classifier's notice into the sender's language
    and records it in the event's `notice_text`, but the only thing the sender's
    client receives is a `message.status` frame carrying `held`/`blocked`. So a
    sender whose message was held sees the status change and not why. That is
    a contract gap for M1/M4 (a notice field on `MessageStatusOut`, or an
    endpoint), not something the gateway should invent. The proposal's promise
    that nothing happens silently is, today, honoured in the audit trail and
    not yet on the sender's screen.

    **PARTLY CLOSED (Week 8).** M4 merged the contract (0.6.0): `MessageOut.moderation_notice` /
    `moderation_notice_language` (author-only, the durable copy) and `MessageStatusOut.notice_text`
    / `notice_language` (the live frame). The gateway now serves both, to the AUTHOR only (a recipient
    who can read a nudged DM sees none, over HTTP and WebSocket: `notices_for_author`), in the
    language it was written in (new `moderation_events.notice_language`), and the mock serves it too.
    What the sender is and is not told: they get the notice text and the status; **never** the
    label, confidence, rationale or model (a precise reason for a block is also a guide to evading
    the classifier; tests pin that none of it reaches the sender). The notice is the one on the
    LATEST event, so after a moderator's ruling the sender sees the status and no older reason.
    **Still open, and M4's:**
    1. **No wording exists for a hold the classifier did not make.** A pipeline failure or a
       watchdog hold (#20) is a SYSTEM event with no notice, so that sender sees `held` and
       nothing else. Today that is silent in exactly the way this item says it must not be (2 of 55
       Telugu notes in the load runs). The words are policy, not engineering.
    2. **A moderator's release or block carries no notice** (`notice_sent` stays `false`, #24e), so
       a sender whose note was held and then blocked sees `blocked` and no reason; one whose note was
       released sees it appear for the recipients and is not told it was a hold.
    3. **BLOCK may owe a notice with no text**: the AI contract sets `nudge_text` "when action is
       NUDGE (or HOLD ...)"; for BLOCK the classifier may return none. Not observed (the real
       classifier has not run).
    4. **HOLD says nothing about how long** or whether the sender sees the outcome; there is no
       SLA, and BLOCK's "may appeal" has no surface until Week 9.
    5. M1's client has to render it.

    **Owners (re-checked 2026-10-08 against what is merged):** 1 and 2 and 4 are **M4's**
    (@sainathanv said on #120 that the system-hold wording is going into his workshop pack); the
    script-guard hold (#120, off by default) is a THIRD kind of SYSTEM hold with no notice, so it
    adds to item 1 and the sender would again see `held` and nothing else; 3 is unobserved (the
    real classifier has not run) and is M3's to say; 5 is **M1's**. Nothing in the gateway is
    waiting on this beyond what is already served.

19. **With the pipeline on, every real browser voice note is held until the
    `webm_opus` decision (#2).** Fail-closed, deliberately: a note that cannot
    be transcribed cannot be ruled on, so it goes to a human. The stopgap
    `AI_ACCEPT_WEBM_AS_OGG_OPUS=true` makes them flow. Worth knowing before
    switching the pipeline on for real users: with the default it would send
    every voice note to the moderators' queue.

    **Still true on `main` (re-checked 2026-10-08), and not closed by anything merged:** the
    staging switch planned for 8 Oct turns the stopgap ON, because a browser recording needs it.
    That makes the demo flow, it is **not** the decision: #2 is M3's (add the enum value or
    transcode), and until it is made every claim that a real browser note works end to end is
    "with the stopgap".

20. **Nothing detects a message stuck behind a dead pipeline.** The dead-letter
    hook holds (or releases) the message when its job dies, and recovery
    re-schedules fan-outs at startup, but a `pipeline_state = 'pending'`
    message whose job vanished (deleted by hand) or whose hook itself failed
    (logged, never raised) waits forever -- and the gate keeps it from
    delivering. A watchdog that holds messages stuck `pending` past a deadline
    is the missing safety net; not built here (it needs a deadline someone has
    to choose).

    **BUILT (Week 8): `app/pipeline_watchdog.py`.** A message is STUCK when its pipeline is
    `pending` and **no `process_message` job is queued or running** for it (a retry waiting out its
    backoff is `queued`; a job whose worker died is `running` with an expired lease and is
    reclaimed, so both are alive). It is deliberately **not** "pending longer than N seconds": the
    load runs (`infra/ai/README.md`) showed legitimate waits of several minutes behind other notes
    with a live job, and an age rule would hold those. A stuck message goes through the same
    fail-closed path as a dead-lettered job: `held` with a SYSTEM event, the sender's devices told,
    and **it appears in the moderator queue**, which is the surface: no new endpoint, service or
    contract. The log line (`pipeline watchdog: held message <id>`) and the event carry the id and
    the reason, never the text or transcript (tests pin that, and that the recipient cannot read it).
    A timed loop like the retention sweeper, only when `PIPELINE_ENABLED`;
    `PIPELINE_WATCHDOG_INTERVAL_SECONDS` (60) and `PIPELINE_STUCK_GRACE_SECONDS` (120). The 120 is a
    guess for races, not a measured number: a message gets its job in the same transaction, so a
    healthy one has none to wait for. **What it does NOT do:**
    1. **A live job that never finishes is not detected.** A job `running` forever is, by this
       definition, alive. Every call it makes has a timeout (`AI_*_TIMEOUT_S`, a 15 s statement
       timeout), so it is bounded, but nothing here proves a wedged handler cannot keep
       renewing its lease.
    2. **Nobody is paged.** `infra/monitoring/healthwatch.sh` only polls Docker healthchecks; the
       signal is the moderator queue plus a log line. If nobody opens the queue, a stuck message is
       held and unread: better than pending forever, not the same as handled.
    3. **The sender is told it is `held` and nothing else**: a SYSTEM event has no notice (#18).
    4. Two gateway replicas were not run; the row lock (`FOR UPDATE SKIP LOCKED`) is shown with a
       second session holding the row.

21. **Closed by the gate: the unlocked pending check on rendering writes.** The
    #87 review noted `upsert_rendering`'s pending check does not lock the row,
    so a write racing the `pending -> sent` flip could land after delivery.
    With the orchestrator, delivery cannot start until the pipeline has
    finished writing (`pipeline_state`), so the race has no writer left in the
    pipeline's own flow. It remains possible only for a writer outside the
    pipeline.

22. **Releasing a held message (Phase 6) must also deliver it.** The renderings
    of a held message already exist (stored, hidden until out), so a release is
    a status flip -- but a flip alone sends nothing: `fan_out_message` is what
    broadcasts `message.new`. The release route has to trigger delivery the same
    way the orchestrator does.

23. **The moderator routes are only as trustworthy as the identity behind
    them — and identity is still a stub.** `app/auth.py` accepts any UUID as a
    bearer token with no signature or expiry, so anyone who knows (or can
    guess) a moderator's user id can act as them: read the queue, hear held
    audio, release or block. The routes check the database role correctly
    (`users.role`; the token-derived role is always `elder`), but that is a
    lock on a door with no wall. Real JWT verification must land before any
    moderator account exists on a deployment real people can reach. Not in
    scope for this phase; recorded because it is the biggest risk the
    console adds.
    **UPDATE (Week 8, step 1 of 2):** signed tokens now exist (`app/tokens.py`, HS256,
    `sub`/`iss`/`iat`/`exp` all required, algorithm pinned) and `AUTH_MODE=jwt` accepts only
    them; a token that looks like a JWT is verified strictly in EVERY mode, and the role is
    read from `users.role` on each request. **The risk above is NOT closed:** the default is
    still `AUTH_MODE=legacy` (a UUID is that user), because the elder app cannot obtain a
    signed token yet (#32), and no deployment runs `jwt`. It closes for a deployment when
    that deployment runs `jwt`. Until then `/moderation*` stays unrouted by Caddy.
    **UPDATE (phase 3a):** closed at the gateway instead, so routing no longer waits for `jwt`. Shown by
    hand on a real stack first: in `legacy`, `Authorization: Bearer <a moderator's UUID>` on
    `GET /moderation/queue` returned **200 with a held message's text**. Now every `/moderation*` route
    refuses a non-JWT bearer (**401** `Moderation requires a signed token`) before the legacy stub runs
    (so no `users` row is provisioned for it); a signed token is verified strictly in every mode, the
    role is read from `users.role` on each request (demote, same token, **403** on the next call), and
    identity is decided before any body, query or message lookup (a non-moderator gets 403 for a real
    and a made-up message id alike). Caddy routes `/moderation*`. A moderator token is minted by an
    operator (`python -m app.tokens <uuid>`). The held-audio route `/media/{id}` had the same hole; see the next update.
    **UPDATE (media):** the already-routed `GET /media/{id}` had the same hole, shown first in a test: a
    moderator's or admin's **bare UUID** fetched a held or blocked message's audio (**200**) in the default
    `legacy` mode. The moderator allowance in `user_can_fetch_media` now applies only when the caller
    reports the token was SIGNED (default fails closed); authors and recipients are unchanged, so the
    elder app, which still sends a bare UUID (#32), is unaffected, and a refused moderator still gets the
    same 404 as a missing id. Not proven on a real stack with Caddy in front (the test is against the app).

24. **Console scope decisions worth confirming with M4.** (a) The queue shows
    only `held` messages; `blocked` ones are not browsable (appeals are
    Week 9), though a block can be reversed by releasing it if the id is
    known. (b) A moderator is a global role (`users.role`); a circle's own
    moderators (`memberships.role`) cannot review their circle. (c)
    `ModerationQueueItem.original_text` is `null` for a voice note per M4's
    contract; M4 answered (0.6.0) with a separate `transcript` / `transcript_language`, which the
    gateway now fills (Week 8), still `null` for a note held before it was transcribed. (d) `contracts/chat/mock/` has no moderation routes, so the console
    has no mock to build against; adding them is a small `contracts/chat/`
    change not made here. (e) `notice_sent` is always `false` (see #18: the sender's notice is now served on `MessageOut`, but
    a moderator's own decisions carry no notice, so what `notice_sent` should mean is M4's call).

25. **Found Week 7 (after Phases 4-6 merged): the read path leaked every
    message that was not out.** `get_messages_since` returned every
    non-deleted message in the conversation whatever its status and whoever
    asked, so a recipient who synced (HTTP or WebSocket) read -- text and
    `media_ref` included -- a message still inside its undo window, one a
    moderator had held or blocked, one the sender had cancelled. Moderation
    and undo were protected only by the fan-out, not by the read path. Fixed
    by `get_visible_messages_since` (the author sees their own in every
    status; everyone else only `sent`/`delivered`; filtered before the page
    limit). **My own Phase 4-6 write-ups overstated what they protected**:
    "hidden until out" covered renderings and the transcript, not the
    original text, and no test read a held message as its recipient. Still
    true and still open: (a) the contract README documents the HTTP sync
    cursor as `?since=` while the gateway route's parameter is `since_id` (a
    client using the documented name silently gets the first page again); (b)
    a message's *author* still reads their own held/blocked text, which is
    intended (their screen needs it) but means "held" is hidden from
    recipients, not from the sender.

26. **The real ASR hallucinates words from non-speech, so "no speech -> hold" never
    fires.** Found by the end-to-end proof (`infra/ai/README.md`): faster-whisper `small`
    transcribed a 2 s sine tone as **"Beep"** and 3 s of digital silence as **"You"**. The
    orchestrator's rule (an empty transcript is held for a person, never delivered
    unclassified) is correct but is never triggered by this ASR; a silent or noisy note is
    delivered with a junk transcript, and moderation rules on a meaningless pivot. The
    place to fix it is `services/ai/speech/` (M3: VAD / no-speech filtering in the engine),
    not the gateway; recorded here because the gateway's safety story leans on it.
    **M3's decision (#98, 2026-10-05):** a VAD / no-speech filter goes in the same change as
    denoise, order denoise -> VAD -> ASR; today `engine.py` calls `transcribe()` with no
    `vad_filter`, which explains "Beep" and "You". Nothing changes in the gateway: an empty
    transcript is already held for a person (`test_a_silent_note_is_held_for_a_human_...`),
    and `contracts/ai`'s `TranscribeResponse.text` has no minimum length, so empty is a valid
    answer. One detail for the service: `detected_language` is still REQUIRED, so an empty
    result must still carry some language. Still open until it ships.

27. **Releasing a pipeline-failure hold does not re-run the pipeline.** In the proof, a
    message whose pipeline died at the moderation stage (service down) was held with a
    SYSTEM event; once a moderator released it, the recipient received it with its
    transcript but **no renderings**, because the render stage never ran and a release is
    a status flip. Options: a release re-enqueues the missing stages (writes are guarded
    to `pending`, so this needs a deliberate "reopen" path), or accept original-only for
    that case. Not decided.

    **A second case (Week 8, the script guard, #120), traced against the code; the question
    is harder than "re-run the stages".** A note held because its transcript is in the wrong
    script keeps that transcript but was stopped before translation, so it has no
    renderings. A moderator's release (`POST /moderation/messages/{id}/release`, `app/moderation.py`)
    is a status flip `held` -> `sent`, one `moderator` event ("Released by a moderator."), and a
    `message.new` broadcast carrying only the renderings that exist. So the receiver gets the
    original audio and the **wrong-script transcript, with no translation and no rendered
    audio**, and nothing in the event says it was a script hold. Two things make "re-run the
    pipeline on release" insufficient for this case: the pipeline skips transcription when a
    transcript is already stored, so re-running the missing stages would **translate the same
    wrong-script text** (or, with the guard on, hold it again); and the ASR is not deterministic
    (the same 30 s Telugu audio gave 8 different transcripts), so a real fix is a "reopen" that
    **clears the transcript and re-transcribes**, or lets the moderator supply the text. Options:
    (a) accept transcript-only on release (today's behaviour), at least with the release event
    saying why it was held; (b) a reopen path that clears the transcript and re-runs the pipeline
    (changes who may write to a non-`pending` message, see #21); (c) the moderator corrects the
    transcript and the pipeline resumes from it. **Not decided; needed before the guard is
    switched on** (raised by M1 on #120; the queue and sender wording are M4's, #18).

28. **Quiet hours are saved but never enforced until the client sends a timezone.**
    `GET/PATCH /me/settings` now exists (`app/users.py`) and the elder app's existing
    PATCH (start, end, language, tts) works against it unchanged. But `is_quiet_hours`
    returns False for a user with no `timezone` (it will not assume UTC), and the client
    sends none -- so a window an elder carefully sets has no effect on push. The fix is one
    line on the client (M1): send `Intl.DateTimeFormat().resolvedOptions().timeZone` with the
    first PATCH. Not done here (`clients/elder-app/` is M1's). A server-side fallback (guess a
    zone from the request) was rejected: a wrong guess suppresses or sends a push at the
    wrong hour with no error anywhere.

29. **What still blocks switching the pipeline on for real users** (after this change,
    `/me/settings` no longer does): the **elder app's identity** is still a client-made UUID, so
    `AUTH_MODE=jwt` (built and verified since Week 8, `app/tokens.py`) cannot be switched on for a
    deployment yet: the app has no way to obtain a signed token (**#32, the live blocker; owner M1
    for the client, with M4/the supervisor for the registration decision**). #23 no longer waits
    for that: held-audio access (`/media/{id}`, #126, merged) and the moderator routes (#125; open
    and approved when this was written, so check that it is merged) accept ONLY a signed token in
    every `AUTH_MODE`, so a bare UUID, which is what `legacy` mode trusts, is not a moderator;
    M1's `timezone` on `/me/settings` (#28; #92, which
    sends `source_lang` so typed messages are not all treated as Telugu, has since merged);
    M4's answers (#24) and a notice surface
    for a held sender (#18); and M3's ASR choice, `webm_opus` handling and the
    hallucinated-transcript problem (#2, #11, #26). Also: Caddy now routes `/me/settings`,
    `/audio-labels/*` and (Week 8, after the gate found them falling through to the elder app's
    404/405) `/onboarding*` to the gateway; it still does not route `/push*`, **deliberately**:
    nothing calls it, so the first client to implement web push adds the route together with its
    check in `infra/caddy/tls_check.py` (which asserts it is not routed today); and deliberately
    not `/moderation*`. Routing `/onboarding*` is necessary, not sufficient: the elder app has no
    call to it (#32).

30. **The Week 7 task names a "denoise" stage that does not exist.** The plan
    (`docs/retro/month-1.md`, "Week 7 -- third layer") gives M2 "denoise -> transcribe ->
    pivot -> moderate -> render per receiver". The orchestrator (`app/pipeline.py`) runs
    transcribe -> pivot -> moderate -> render. There is no denoise contract in `contracts/ai/`
    and no denoise service or engine in `services/ai/`, so there was nothing to call -- and I
    did not record that when I built the orchestrator, which is how it went unnoticed until a
    completeness check against the plan. Whether it belongs inside the speech service (no
    gateway change), as its own stage with a contract (I would add an optional stage that
    degrades to the original audio), or not in Month 2 is M3's call: asked on #98. Not
    measured: whether denoising would help real noisy recordings at all. Related, and possibly
    the same fix: the ASR hallucinating words from silence and tones (#26).

    **RESOLVED (2026-10-05, M3 on #98): denoise lives in `services/ai/speech/`, before ASR.**
    No gateway change and no new contract; the orchestrator keeps sending the same request.
    It will be RNNoise (`pyrnnoise`), behind a switch that ships OFF until M3 has A/B'd it on
    real noisy Telugu recordings (nobody has shown denoising helps Whisper; it can hurt). It
    covers the faster-whisper service only; M3 will test it in front of
    `speech_indicconformer` too and add it there only if it helps. So the Week 7 line's
    "denoise" stage exists as a service-side step that is currently off, not as an
    orchestrator stage.

    **CORRECTED (2026-10-07, M3 on #98 -- the paragraph above is superseded):** denoise covers
    **both** ASR services (faster-whisper `speech` and `speech_indicconformer`), not only
    faster-whisper; order is denoise -> no-speech guard -> ASR; still **OFF by default** until
    M3's A/B on real noisy recordings. His PR #121 carries the code; nothing in the gateway
    changes. **Still not measured by anyone:** whether denoising helps at all.

31. **The real ASR is not adequate for Telugu on current evidence, and the fix is not
    decided.** The real-services proof (`infra/ai/README.md`) gave the same synthetic Telugu
    sentence three different transcripts (two scripts, one in Devanagari), and the wrong
    meaning reached readers with no signal; latency ranged ~6-37 s (unexplained). M3
    (#98): `faster-whisper small` is not adequate; he expects `speech_indicconformer` to be
    the Telugu path with faster-whisper for Hindi/English, but is not deciding until he has
    compared small / medium / IndicConformer (CTC and RNNT) on real recordings with latency
    (his Week 8 tuning), and will check whether the latency spread is decoder fallback.
    **At his request the orchestrator is NOT pointed at a per-language ASR split yet**
    (*built since, off by default: see the 2026-10-08 update below*). The size of
    the risk is unmeasured: the test speech was synthetic and one sentence.

    **UPDATE (Week 8 load runs, `infra/ai/README.md` "Ten notes at once"):** the spread is
    larger and it is not only latency. The same Telugu clip took **7 s in one run and 30 to 60 s
    in two others** (5 s of audio); across 55 Telugu notes the ASR produced **41 different
    transcripts** (Hindi: 30 notes, 4 transcripts, one per synthesized file); **2 of 55 Telugu
    notes came back as garbage characters, the translation was empty, and the pipeline held them**
    (fail-closed worked; the sender is told nothing, #18). The "decoder fallback" guess is still
    unproven. `AI_TRANSCRIBE_TIMEOUT_S` is 120 s against a 60 s worst case for 5 s of audio. A
    30 s Telugu note was measured afterwards (`infra/ai/GATE_WEEK8.md`, #117): 74 to 120 s, three
    of eight within 2 s of that timeout, none over it. Still synthetic speech.

    **UPDATE (2026-10-08):** (1) the 74-120 s were whole-pipeline times; measured per stage, the
    ASR call alone on a 33.5 s Telugu note took 130.3, 67.0, 114.5, 69.7, 75.9, 70.3, 83.8 and 121.5 s
    (**2 of 8 over the 120 s timeout**; p50 79.9 s; Hindi 15.7-15.9 s), MT 1-13 s, render 2-43 s
    (`infra/ai/GATE_WEEK8.md`, follow-up). The decoder's time scales with the audio and the text it
    emits, which is `services/ai/speech` (**M3's**). **Gateway side, done:** the transcribe timeout is
    now `max(120 s, 6 s per second of audio)` capped at 600 s (`AI_TRANSCRIBE_TIMEOUT_PER_AUDIO_S`,
    `_MAX_S`), and `docker-compose.ai.yml` now actually passes the AI timeouts and the script-guard
    switch to the gateway (before, `.env` settings for them were silently ignored). (2) **M3's
    decision (#98):** Telugu and Hindi go to `speech_indicconformer`, English to `speech`, `language_hint`
    always passed; **nothing is routed until M3 posts measurements**. **Mine, not started:** the
    per-language routing setting (off by default), the IndicConformer image and compose entry, and a
    check that the HF account behind the token accepted that model's terms (it had NOT, status 403, on
    the token in my own server `.env`; staging's token was not checked).


    **UPDATE (2026-10-12):** the wrong-script guard is now **ON on staging** (M1's `.env`, since 9 Oct). On 11 Oct it
    held six Telugu notes (reasons such as "only 0% of its letters are Telugu"); the sender sees only "held". Interim
    sender wording was drafted for M4 to approve in #149 and is not built. The speech service now detects only among
    en/hi/te (#140, merged; not on staging yet). A text-only comparison (`infra/ai/mt_compare/README.md`) found the
    translator accurate on typed Telugu, so the garbling is the transcript.

    **BUILT, all off (2026-10-08, `feat/m2-indicconformer-image`):** (a) `infra/ai/Dockerfile.speech_indicconformer`
    and a compose service `speech-indic` behind the `indic` profile (a plain `up` and `staging-ai.sh`
    never start it); (b) `AI_TRANSCRIBE_URLS_BY_LANGUAGE`, a JSON map from the sender's DECLARED language
    to an ASR base URL, empty by default so every note goes where it always did; an undeclared note and
    English stay on the default service (IndicConformer has neither). **Not done, deliberately:** nothing
    is routed (M3 posts measurements first); **no automatic fallback** to faster-whisper when a routed
    service is down (a retryable error like any other; say so if you want one). The model cannot be
    started with the token on my server until its terms are accepted (status 403 on 2026-10-07).

32. **The elder app has no way to obtain a signed token, so `AUTH_MODE=jwt` cannot be
    switched on for staging yet.** The app mints its own random UUID in the browser
    (`crypto.randomUUID()`, `window.__satToken`) and sends it as the Bearer token; nothing
    server-side ever issued it. The only issuer is onboarding's `/activate` (a family member
    invites; the elder scans a QR), which now also returns a signed `access_token` -- but
    the elder app does not call onboarding (Caddy routes `/onboarding*` since Week 8, on a
    deployment whose Caddy has the new Caddyfile). The 36
    users on staging hold client-made UUIDs, so a cutover also strands them. Options, a
    decision for M1 (client) and M4/the supervisor (is open self-registration acceptable?):
    (a) the elder app uses the QR onboarding flow; (b) a self-registration endpoint that
    creates a user and returns a token -- simple, but then anyone can mint accounts, which is
    exactly as open as the stub is today; (c) keep the UUID for existing users and require
    signed tokens only for moderators/admins (a role-based `AUTH_MODE`). Not built: no
    endpoint was added without that decision. A moderator today gets a token from an
    operator: `python -m app.tokens <user-uuid>`.
    **Owner and state:** M1 (the client has to call onboarding or choose another way) with M4/the
    supervisor (is open self-registration acceptable?). The gateway side is done: `/activate`
    returns a signed `access_token`, Caddy routes `/onboarding*` (#124, merged), and the
    moderator/held-audio surfaces no longer depend on this (#23). It is the live successor of #23
    for everything about the elder's identity: until it is decided, `legacy` stays the default
    and a bare UUID still is that user for every route that is not a moderator surface.

33. **What a signed token still does not do.** No revocation (a stolen token works until it
    expires, 30 days by default, `AUTH_TOKEN_TTL_SECONDS`), no refresh, no secret rotation.
    `JWT_SECRET` signs both session tokens and onboarding invites (the formats cannot be
    confused, but a weak secret weakens both; CI uses a 21-character placeholder and nothing
    enforces a minimum length). The WebSocket takes the token in the URL query (`?token=`,
    because browsers cannot set headers on a handshake), so it can appear in proxy and access
    logs; a short-lived ticket exchanged over HTTP first would avoid that. An unknown `sub`
    is a 401 and is not provisioned, which is the intended change from the stub.

34. **A devotional word was translated into an unrelated one, and nothing flags it.** On typed Telugu
    (`infra/ai/mt_compare/README.md`, 2026-10-12) the production chain's English→Hindi step turned "There will be no
    satsang tomorrow morning" into "कल सुबह कोई शतरंज नहीं होगा" ("no chess tomorrow morning"). *bhajan*, *puja* and
    *prasad* survived in the same run, so this is that word, not devotional vocabulary in general; others may exist. The
    Telugu→English step was right on all 13 sentences, so the translator is not the source of the garbled notes (the
    transcript is). **Owner: M3** (`services/ai/render`): a small list of protected terms kept out of translation, or a
    check that a known term survives, would remove it without a new model. Not built; the gateway cannot tell a wrong
    translation from a right one. Related and also unfixed: the Hindi sometimes slips tense ("a bhajan happens").
    Larger or newer open models were compared and none beat the current one on this data (Sarvam-Translate 4B fixes the
    word but invented a fact and addresses elders as "tum"); the IndicTrans2 1B and Indic→Indic models could not be
    tested because the Hugging Face terms are not accepted on the account behind the token (403).

35. **A bhajan-room lead could rejoin as a speaker after their turn.** A token's `canPublish` is
    applied again whenever someone joins with it, and the hand-over's `UpdateParticipant` changes
    only the live session. Two layers now: the publish-capable token lives two minutes
    (`PUBLISH_TOKEN_TTL_S`, `app/livekit.py`; the listener's an hour; **LiveKit v1.13.9 also accepts
    an expired token for exactly 60 more seconds**, measured by M2 on a throwaway LiveKit, so on its
    own the token leaves a window of about three minutes), and LiveKit's `participant_joined`
    webhook (`app/livekit_webhook.py`, `/internal/livekit/webhook`, signed with the API secret,
    reachable only inside the compose network) makes the gateway set the joiner's permission to what
    the database says, under the room lock. It also lets a lead who joined muted speak. **Shown
    against a real LiveKit** (`infra/livekit/webhook_check.sh`): after a real WebRTC join LiveKit
    sends `participant_joined` (a signalling-only join sends nothing), the gateway's own signature
    check accepts its signature, and the event carries the room name and the person's identity.
    **Not shown:** the whole chain end to end (the permission really changing on a live session) and
    the time between a join and that change, during which audio could leak. If LiveKit cannot be
    reached the answer is a 502 and the person keeps what their token gave them, so the short token is
    still the first line of defence. Found by M2's review of #151. **Owner:** M1, to show it on a real
    LiveKit with real devices (deferred, see #36).
    **Closed, Dec 2026: the bhajan rooms were removed** (karaoke sessions replace them, #188 and the removal PR), so
    this no longer applies.

36. **Bhajan rooms: what is not done, and why.** (a) *TURN over TLS on 443* (the plan's fallback for
    networks that block UDP and TCP 7881): not built. Ports below 1024 are not ours on the shared
    server (no root; `:80` is the system Apache; see `infra/satsang/INGEST_FINDING.md`) and TLS
    needs a certificate for a real name, which we do not have (the domain question is open).
    A high port would work for some networks but is not what the plan promises. (b) *The
    "five devices in one room" test* ("done when" for Weeks 9 and 10): deferred by M1 on 12 Oct,
    because no phones and not enough people with devices are available; to be run in about two
    months. Whether the college firewall (Sophos) lets LiveKit's UDP 7882 or TCP 7881 through is
    only knowable then. When it is run: LiveKit added to staging with the `LIVEKIT_*` values and
    a Caddy restart, the gateway rebuilt (#155 first), one lead and four listeners on separate
    devices with headphones, check that only the lead is heard, that a hand-over is one tap, and
    that the old lead cannot speak after (also by rejoining). **Until then Weeks 9 and 10 are
    built and tested in software, not demonstrated.** **Owner:** M1.
    **Closed, Dec 2026: the bhajan rooms were removed** (karaoke sessions replace them, #188 and the removal PR), so
    this no longer applies.
37. **A publish that arrives while the satsang is already live used to END it. Fixed: it is now
    refused.** Measured on the real stack: a second ffmpeg publishing to the same URL while the first
    connection was still open was accepted by the hook, then refused by nginx-rtmp ("Already
    publishing"), and nginx still sent the done-hook for that refused connection: the gateway logged
    `ended (publisher stopped)` and the first connection's own done-hook later got 409. **Decision
    (the owner delegated it; option A of three): the publish hook refuses a publish for anything but
    a scheduled satsang.** Checked on the real media server after the change: the second publish gets
    a 403 from the hook, nginx never starts it, **0** done-hooks are sent for it, the row stays
    `live`, and the first publisher's own stop sends the one done-hook that ends it. What this does
    NOT fix, and why it was the cheaper option: a speaker who reconnects while the old connection is
    still counted as live is refused until it is dropped (the media server drops a silent publisher
    after 30 s, #38), and a dropped speaker still cannot resume once the satsang has ended. Both
    need the grace period of #43, which needs a status the table does not have and so a second
    migration. A lost done-hook now also locks the speaker out, where before they could reconnect;
    a moderator ends it by hand (`POST /sessions/{id}/end`, and the End button on the admin page).
    The other two options, for the record: keep nginx's connection id and ignore a done-hook from
    any other (needs a column, so a migration); or the grace period itself. **Owner:** M2, Week 10
    (the grace period).
38. **A publisher that goes silent without closing its connection.** With no idle limit the
    row stayed `live` for the whole 2 minutes it was watched (the HLS playlist started returning
    404 after about 75 s, so listeners got nothing while the app said live), and only one satsang
    can be live, so it blocks the next. The media server now drops a publisher silent for 30 s
    (`drop_idle_publisher`, overridable): measured, the row ended at about +30 s. The cost is the
    same as #50 (d): that satsang is over, and a speaker who comes back with the same URL is
    refused. The freeze was a stopped process (SIGSTOP), **not a real radio drop**; how a real
    phone behaves (does its OS close the socket? after how long?) is unmeasured.
    **Owner:** M2, Week 10.
39. **What a listener sees when a satsang ends.** The playlist never gets `#EXT-X-ENDLIST`: it
    freezes for about 64 s, then returns 404, and the last two segments stay in the media
    server's memory until its container restarts (about 40 KB each; harmless, but fetchable by
    anyone who knows the session id). A player therefore stalls and then errors; the listener's
    screen has to learn that the satsang ended from the session listing, not from the stream.
    Also: every segment declares an empty H.264 video stream next to the audio (ffprobe: 0x0, no
    frames) because nginx-rtmp always writes both. ffmpeg plays it, and so does headless Chrome 155 with
    hls.js 1.5.17 (2026-10-16: hls.js builds an audio-only buffer and ignores the empty track; decoded output
    verified non-silent). **No phone and no Safari has been tried**: `infra/satsang/REHEARSAL.md`.
    **Owner:** M2, Week 10 (the join screen and player).
40. **`/hls` has no login, so a stream address is a capability URL. DECIDED 2026-10-16: kept, because a
    satsang belongs to the whole organisation; reopen if that stops being true.** Anyone who has a live
    satsang's id can listen. The id is a UUIDv7 (48 bits of time, 74 random), the listing that shows it
    needs a signed-in user, and the path travels inside HTTPS, so it is not visible on the network. That
    is coherent while every signed-in user may hear every satsang, which the contract, the model, the
    listing and the reminder's audience all say (#44): **no satsang table, contract shape or query mentions
    a circle.** The incoherent combination, a circle-scoped satsang whose stream anyone with the URL could
    hear, does not exist in the code, and `tests/test_satsang_scope.py` fails if somebody introduces one.
    **The options, costed.** (a) Leave it: chosen. (b) An `auth_request` or `forward_auth` per request:
    a listener fetches one playlist and one segment every 4 s (read off the events of a headless hls.js
    run), so 60 listeners are about 30 requests a second through the gateway. Measured on a throwaway
    gateway, one run, a loopback client, `GET /me` as the stand-in for an auth-only check: p50 7 ms, p95
    8 ms at 30 req/s; p50 6 ms, p95 7 ms at 120 req/s (240 listeners); at 400 req/s the test collapsed
    (2973 connection errors and 1021 timeouts of 4000; I did not separate my thread-per-request client
    from the single gateway process). So load is not the objection at pilot size; **coupling is**: the
    gateway would sit in the audio path, a gateway restart (the deploy plan recreates it) would stutter
    every live stream, and the gateway has frozen on a burst of new browsers before (#154, fixed in #155). (c) A signed, expiring PATH
    (`/hls/<exp>-<sig>/<id>.m3u8`) checked by the media server itself: Debian's nginx 1.26.3 has
    `secure_link` and `auth_request` (checked), so the gateway is not in the stream path; the listing
    would mint one path per listener, which fits the `hls_url` string the contract already has. The path
    and not a query, because a player resolves segment URLs against the playlist's path and drops its
    query. Costs: a shared secret, an md5-based check, an expiry that must outlast the longest satsang
    (so a leaked URL still works until then), and a per-viewer address. Not built. (d) Scope satsangs to
    the organisation by definition: that is #44, and this entry now records it as the reason. **Reopen
    when** a satsang is ever scoped to a circle, the stream is exposed beyond the campus, or a discourse
    is meant to be private: then (c) comes first. **Owner:** M2. Decided by the argument in the pull
    request that changes this entry.
41. **Week 9 does not remind anyone.** Nothing tells a user that a satsang is about to start: no push,
    no spoken reminder, no job that looks at `scheduled_start_at`. The sessions table has a
    `reminder_sent_at` column and nothing writes it. The plan puts the reminder 30 minutes before the
    start, as push plus TTS audio, in the user's language. **Owner:** M2, Week 10.
42. **Week 9 had no screen for listeners; Week 10 added two, and what is still unproven.** The
    elder app now has `/satsang` (what is on and what is next) and `/satsang/<id>` (one big button;
    `elder_app/pages/satsang_*.py`), reached from a bilingual card on the home screen. An earlier
    version of this entry said the "Satsang" tab in the bottom navigation was a placeholder that does
    nothing. **That was wrong:** the tab shows the circles list, and it is untouched. Played for real
    in a desktop browser against a stand-in gateway with real HLS (hls.js playing, stopping when the
    list says ended, recovering when a cut stream came back). **Not done:** no phone, no iPhone, no
    3G, and the Telugu wording has not been read by a native speaker. The certificate case is
    reproduced as "the stream never loads", not as an untrusted certificate. **Owner:** M2, Week 10.
43. **A speaker whose phone drops cannot resume, and a satsang whose end-of-stream never arrived blocks the next.
    DECISION 2026-10-16: the grace period is DEFERRED to Week 16 (hardening), not built in Week 10.** **What a drop
    does today.** The media server reports the stream gone (the phone closes the socket, or goes silent for 30 s,
    #38) and the gateway's done-hook sets the satsang `ended`; the database allows only `scheduled -> live|cancelled`
    and `live -> ended`, so **`ended` is final**, and a publish for anything but a `scheduled` satsang is refused
    with 403 (#37, measured on a real stack). For a 40-minute discourse on campus Wi-Fi: the speaker's app loses
    its connection and fails to reconnect, with no word of why (what Larix prints is **unknown**: it has not been
    installed); the listeners hear the buffered 10 to 15 s, then silence, then the screen says "waiting for the
    speaker", then "This satsang has ended", with the discourse half over and nothing recorded (and #52 says the end
    is cut off early); the moderator cannot restart it: they **schedule a new satsang** (a new id, key and ingest
    URL), the speaker re-enters it, the listeners return to the list. About 2 minutes of work and the earlier part
    is lost. **Measured, with a caveat:** a real ffmpeg publish to the real media server, the real player and hls.js
    in headless Chrome, and the "drop" a `SIGSTOP` then `SIGCONT` of the publisher, **not a radio drop**: a pause
    of 15 s changed nothing but the sound (about 12 s of buffer, then a 5 s stall, then it resumed; no done-hook);
    25 s likewise (a 17 s stall); 40 s was dropped by the media server before it ended and the publisher never came
    back. **Not measured: whether a real phone's connection survives a Wi-Fi drop at all** (does its OS close the
    socket? after how long?): that is REHEARSAL.md step 10, and it decides whether this is rare or routine.
    **The price, counted, of a grace period** (an `interrupted` status; the done-hook sets it and enqueues an
    end-if-not-resumed job on the queue that exists; a publish for an interrupted satsang with the same key goes
    live again; the same job is the watchdog for a lost done-hook): about 13 production files (the new migration, the
    model, the routes and hooks, the contract and its mock, the elder pages and the admin page), about 450 lines,
    and about 40 new tests (about 650 lines) plus edits to the existing ones that name a status (the status values
    appear in about 17 files I own); **a contract change**
    (`SatsangStatus` gains a value, so `CONTRACTS_VERSION` goes 0.10.0 to 0.11.0 and 12 files carry the version,
    golden fixtures other members own among them); it rewrites the status trigger, the one rule that keeps the
    table honest; it is the **fourth** revision on a chain whose second and third (`d3a9f1c27b58`, `c8f2a6d41e93`)
    are in unmerged PRs, so it must be built on top of them and the deploy plan's migration round trip redone; and
    the only part that touches the real media server (a reconnect while the old connection lingers) needs a fresh
    real-stack proof. **Why deferred:** the whole price is spent on a failure nobody has seen on a real phone; the
    checkpoint is days away and six Week 10 PRs are still unmerged; the recovery costs about 2 minutes and is written down
    (REHEARSAL.md: "the manual way out"). **What would change it:** step 10 showing that an ordinary drop (a phone
    switching access points, a screen lock) ends the satsang; or a speaker who cannot re-enter a new URL in time.
    **Not changed meanwhile:** `drop_idle_publisher` stays 30 s (raising it widens the window in which a lost
    done-hook leaves a satsang live). **The Week 16 design, so the work is not rediscovered:** `interrupted` status
    plus `interrupted_at`; the done-hook sets it unless a moderator ended it; the job ends it after a grace period if
    no publish arrived; the contract change is its own PR with the mock, merged first. **Owner:** M2. **Date:** decided
    2026-10-16, to be built in Week 16 unless step 10 reopens it earlier.
44. **A satsang is organisation-wide, not scoped to a circle.** The base setup does not say; decided
    from the documents: the Month 3-4 plan lists the satsang's data as "sessions (title, speaker, start
    time, stream key, status, reminder sent)" with no circle, while the bhajan rooms, the listen
    sessions and the events in the same plan each name one; the proposal describes a satsang as a
    "scheduled one-to-many broadcast" for the organisation (objective O4, section 7.4), and circles
    as groups "by locality or seva interest". So every signed-in user sees every scheduled satsang in
    `GET /sessions`, and anyone who has a session's id can fetch its stream (#40). If the organisation
    wants a private satsang, the change is a nullable `circle_id`, a filter in the listing, and a
    token check in front of `/hls`. **Owner:** M2; revisit only if asked.
45. **Recording and replay are out of scope.** The media server does not record (`record off`), the
    HLS segments live in memory and are deleted a minute or so after the stream stops (the last two
    stay until the container restarts, #39), and nothing stores a satsang for later. The base setup
    does not include it. The Discourse archive in the plan works on recordings an administrator
    uploads, so it does not need this feature to record anything. Do not assume a satsang can be
    heard afterwards. **Owner:** nobody in Weeks 9 and 10.
46. **What a listener who joins late hears.** The playlist keeps 32 seconds (eight 4-second segments:
    `hls_fragment 4s`, `hls_playlist_length 32s`), and a player starts three segments behind the live
    edge. So someone who joins mid-discourse hears it from about 12 seconds ago, on a stream that
    measures 15 to 17 seconds behind the speaker, and cannot go back further: there is no earlier
    audio to fetch. A listener whose connection stalls for more than about 20 seconds falls off the
    front of the playlist and must jump to the live edge (not provoked: 0 of 6 runs at the
    default settings). Someone who opens the page before the satsang starts gets a 404 for the playlist, not a
    "not yet": the player has to read the session's status and retry. **Owner:** M2, Week 10.
47. **The admin page was a first cut; two of its limits are fixed, the rest stay.** *Fixed
    (2026-12-11, not yet merged):* (a) the speaker is picked from a list of names when the token is
    an administrator's: the page's browser script reads `GET /admin/users` (administrators only),
    keeps names and ids and nothing else, and fills a `<select>` itself, so no id passes through
    State and no gateway change was needed (a route for moderators would hand every member's id to
    a moderator, and in `AUTH_MODE=legacy` an id is a credential, so none was added); (b) the page's
    words are in English, Telugu and Hindi, chosen on the page and remembered in the browser; (c)
    CI runs the elder-app tests (job `elder-app-tests`, Node and jsdom installed, a skipped test
    fails it). *Left:* a **moderator's** token still types the speaker's user id (the list is
    admin-only, #32 for a real login); a speaker still has no list of their own satsangs and pastes
    a session code; people added after the page was opened appear in the list on the next visit;
    two people with one name read "Name" and "Name (2)" and nothing else tells them apart; the
    **Telugu and Hindi were written by the author of this code and no native reader has read them**;
    and what was run was a real browser against a stand-in gateway on a laptop, not a phone and not
    the real gateway. **Owner:** M2 for the page; M1 for #32.
47. **The admin page is a first cut.** It takes a pasted signed token (there is no login for an
    administrator in the app, see #32), the speaker is a user id typed in because there is no user
    directory to pick from, a speaker has no list of their own satsangs (they paste a session code
    the administrator gives them), and it is in English only. The elder-app tests are not run by CI
    (`.github/workflows/ci.yml` has no job for them), so they run on a developer's machine, and the
    browser-script tests need Node. **Owner:** M2, Week 10 for the page; M1 for #32.
48. **An elder cannot ask for one satsang, only for the list; "ended" is inferred.** There is no
    `GET /sessions/{id}` for a listener, and the list leaves a satsang out the moment it ends, so the
    listen screen says "ended" when a satsang it saw live (or was playing) leaves the list, and "not
    on the list" for an id it never saw. Up to 12 seconds can pass between the end and the words.
    A single-satsang route that answers `ended` and `cancelled` too would make both exact; it is a
    contract change (its own PR, mock first), so it is not made here. **Owner:** M2, Week 10 (the decision is the user's).
49. **The reminder holds a database connection and a row lock while it sends every push.**
    `satsang_reminder.deliver` calls `send_push` once per recipient inside the job's transaction,
    with the satsang row locked `FOR UPDATE` and the worker's pooled connection held until the job
    completes. `send_push` never raises, so one slow or dead endpoint does not fail the job, but it
    does keep the lock, and anything else that wants to update that satsang (end it, move it) would
    wait for it. With the pilot's few subscribers that is harmless; with many subscribers or a slow
    push service the time grows with their number. **Not measured:** neither the time per push nor the
    pool headroom was timed for this. A fix is to decide and render under the lock, send outside any
    lock, and record `reminder_sent_at` in a second transaction; that trades "at most once" for "at
    least once" if the process dies between the two, which is the user's decision. (The Phase 2
    version renders before it takes the lock the second time, so only the sends remain inside it.)
    **Owner:** M2, Week 10. Raised in review on #170.
47. **The admin page is a first cut.** It takes a pasted signed token (there is no login for an
    administrator in the app, see #32), the speaker is a user id typed in because there is no user
    directory to pick from, a speaker has no list of their own satsangs (they paste a session code
    the administrator gives them), and it is in English only. The elder-app tests are not run by CI
    (`.github/workflows/ci.yml` has no job for them), so they run on a developer's machine, and the
    browser-script tests need Node. **Owner:** M2, Week 10 for the page; M1 for #32.
48. **An elder cannot ask for one satsang, only for the list; "ended" is inferred.** There is no
    `GET /sessions/{id}` for a listener, and the list leaves a satsang out the moment it ends, so the
    listen screen says "ended" when a satsang it saw live (or was playing) leaves the list, and "not
    on the list" for an id it never saw. Up to 12 seconds can pass between the end and the words.
    A single-satsang route that answers `ended` and `cancelled` too would make both exact; it is a
    contract change (its own PR, mock first), so it is not made here. **Owner:** M2, Week 10 (the decision is the user's).
49. **The reminder held a row lock and a connection through every push, and `webpush()` had no timeout.
    FIXED 2026-10-16.** **Measured first** (all on the shared server; the push service is a loopback
    stand-in unless it says FCM; one run each unless a count is given). One `send_push` call: stand-in
    answering at once 11 ms mean (n=10); answering after 0.2 s, 207 ms; a 410, 17 ms; port refused 11 ms; a
    name that does not resolve 10 ms; **real FCM, via a headless Chrome subscription: 299 to 904 ms
    (6 sends, two runs), HTTP 201, and 250 to 292 ms with HTTP 410 for a subscription that does not
    exist, after which the row is deleted** (arrival at the browser was not observed). A stand-in that
    accepts the connection and never answers: **still blocked after 150 s, no timeout is set**; a blackhole
    address: 76 s. The pool is SQLAlchemy's default, 5 + 10 = 15 connections (app/db/base.py sets
    neither); during a 15 s reminder the handler held **1**, in state `idle in transaction`, so 14 were
    spare. And Postgres kills a connection idle in a transaction after 30 s (the same file). **What that
    did, with the REAL jobs worker and handler, five subscribers, the third bad:** the hanging one
    wedged the worker for good (the job stayed `running`; users 4 and 5 were never reminded; users 1 to 3
    were); the blackhole one failed the job after 76 s (`OperationalError: server closed the connection`:
    the 30 s limit had already cut it), the job was requeued, and **the retry pushed users 1 and 2 a
    second time** and still never reached 4 and 5. **A correction to this entry's first version:** it said
    sending outside the lock would trade at-most-once for at-least-once. The old code was already
    at-least-once, with the whole audience as the duplicate: a crash after some pushes rolled the batch
    back and the retry sent all of them again. **Chosen: at-least-once with a per-recipient ledger.** Which
    mistake is worse for this product: an elder who hears the reminder twice, or none? None: the
    reminder is how an elder who is not looking at the app learns of the discourse, a duplicate "starts in
    30 minutes" costs a second of annoyance, a missing one costs the discourse. At-most-once (stamp, then
    send) would make a crash lose the reminder for EVERYONE; the ledger (a claim before each push,
    completed after it, taken over after `CLAIM_LEASE`) makes a crash cost one duplicate, for the one user
    in flight. **After, same harness:** the hanging subscriber costs 5 s and everyone is reminded; the
    blackhole one costs 3 s, four are pushed, a second run pushes nothing. Tests:
    `test_satsang_reminder_send.py`, which kills the process after a push, after a claim, and before the
    timestamp. **Costs:** one table and a third migration (`c8f2a6d41e93`, after `d3a9f1c27b58`: still
    one head); a timeout on `send_push`, a function shared with the message pushes (one constant, one
    keyword); sends are one at a time, so the worst case is every recipient dead at 8 s each (60 of
    them, 8 minutes, inside a 30-minute lead): parallel sends are the next step if the audience grows.
    **Owner:** M2. Raised in review on #170.
50. **A satsang's stream key crosses the campus network in clear, and the ingest hook's secret sits
    in a URL.** The hook (`POST /sessions/ingest/publish`, called by the RTMP server) is
    protected by a shared secret, the stream key and what the key is worth (`app/satsang.py`
    module docstring), and for the hook that is enough: an attacker without a valid key changes
    nothing, and one with a key could already broadcast by publishing to the RTMP port. The weak
    point is the key. **RTMP on 1935 carries it unencrypted** (`infra/satsang/INGEST_FINDING.md`),
    so anyone who can watch one publish handshake on the same network learns a key that works
    until that satsang ends. Its life is bounded (only while the satsang is scheduled or live,
    only from an hour before the start, dead after it ends, one live at a time), which shortens
    the exposure and does not remove it. RTMPS or WHIP would, and both need a trusted certificate,
    which waits on the domain decision.
    Smaller, all true now: (a) the secret is in the callback's query string, so it appears in the
    gateway's own access log (measured on a real stack: 8 access-log lines carried it) and is
    one value for both hooks (the media server now adds it itself, so it is in the gateway's
    access log and in the media server's rendered config, nowhere else; 0 lines in the media
    server's, Caddy's and Postgres's logs, measured); (b) Caddy must never route
    `/sessions/ingest*`: it does not (`/sessions` is not routed at all), and
    `infra/caddy/tls_check.py` now fails if it ever is; (c) nginx-rtmp keeps the callback's
    query string and posts form fields `name` and `key` (the URL's argument): **measured**, and
    the reason the stream is named by the session id and not by the key (see `app/satsang.py`);
    (d) a speaker whose connection drops ends the satsang (the done-hook fires) and cannot resume,
    while a satsang whose done-hook never arrives stays live until a moderator ends it by hand
    (`POST /sessions/{id}/end`); a grace period and a watchdog are one design. #37 and #38 are
    what the real media server showed about (d). **Owner:** M2, Week 10.
53. **Week 10 close-out ledger, 2026-10-16: which satsang questions the week closed, which are open, and who has them.**
    Written as one entry, not as edits to #37-#50, because six unmerged PRs each rewrite some of those entries and
    this keeps the merges apart. Numbers are `main`'s (the stream-key entry is #50 here and #36 in the PRs that
    predate #173). **Verdict of the week's gate: FAIL** (`infra/satsang/GATE_WEEK10.md`): nothing runs on staging and
    no person has used any of it. *Closed by the week, in code, on throwaway stacks:* #37 (a publish for a live
    satsang is refused; on main); #38 (a silent publisher dropped after 30 s; on main); #41 the reminder job (PRs
    #170, #171, #177, not merged); #42 the listener screens (#172, not merged); #40 decided, kept as a capability URL,
    with a tripwire test and reopen conditions (#177); #44 decided, with the same tripwire (#177); #49 fixed, the
    reminder no longer holds a lock through its pushes (#177). *Open, owner and date:* #43 the dropped speaker:
    **deferred to Week 16 by decision on 2026-10-16**, workaround in REHEARSAL.md (PR #178), reopens if rehearsal step 10
    shows an ordinary drop ends the satsang, M2; #50 the stream key in clear, waits on the domain and certificate
    decision, M2 and the user; #39 what a listener sees at the end, and whether a phone's browser plays the declared
    but empty H.264 track, M2, rehearsal steps 7 and 8; #45 recording and replay, nobody, out of scope; #46 late
    joiners, M2, step 9; #47 the admin page's first-cut limits, M2, and #32 (an administrator's sign-in) for M1.
    *Broken or found by the rehearsal preparation and the measurements, all in PRs not yet merged:* #51 the reminder
    reaches no phone and nothing plays its audio (M1's files: a service worker, a subscribe call, `/push*` routed);
    #52 the listener's screen cuts off the last 10 to 15 s of a discourse (M2, #175); #48 the elder app can ask for
    the list but not for one satsang, so "ended" is inferred (M2, #172); the deploy order has three migrations and an
    old gateway image cannot start once they are applied (`DEPLOY.md`, #176). *What the week did not do:* put anything
    on staging (needs M1's written go), run a rehearsal with a phone (`REHEARSAL.md`), have a native speaker read the
    Telugu reminder, or measure the glass-to-glass delay (predicted about 15 s). **Owner:** M2 for all of it except
    the items named for M1; **date:** 2026-10-16; the next review is after the rehearsal.

54. **A karaoke recording is loaded whole into the gateway's memory for every download.**
    `GET /karaoke/songs/{id}/audio` reads the recording (up to 15 MB, `MAX_SONG_AUDIO_BYTES`) from
    Postgres into memory and sends it in one piece, in a sync handler. When a session starts, every
    elder who joined fetches it at once: 30 elders and a 15 MB song is up to ~450 MB, plus the same
    over the database connection (arithmetic, **not measured**; raised by M2 on #187). It matters
    most on a 512 MB host such as the Render trial. Already in place: the browser keeps the
    recording for a day (`Cache-Control: private, max-age=86400`), and the URL carries a version
    (`?v=<size>`), so a re-upload is not served stale. **Options if it bites:** stream the bytes
    from the database in chunks (`substring(audio from ... for ...)`) instead of loading them
    whole; or store recordings as files or in object storage and let Caddy serve them; or cap songs
    lower (a 3-minute MP3 at 128 kbit/s is about 3 MB). **Owner:** M1; **date:** 2026-12-08.
## Decisions: family onboarding and faces before names (Week 13 design, 2026-12-25)

55. **The flow.** A family member, signed in on THEIR phone, enters the elder's name, takes a photo,
    picks the language and the circles, and gets a QR. The elder's phone scans it with its normal
    camera, opens the existing `/claim` page and signs in with one tap. `POST /onboarding/family`
    (contracts/chat/family.py). **Owner:** M2; **date:** 2026-12-25.

56. **Sign-in reuses M4's single-use claim, unchanged.** The QR holds `<elder app>/claim#claim=<code>`;
    `issue_claim` (app/db/claims.py) and the `/claim` page are not edited. The older invite QR holds a
    bare token, which a phone camera cannot open, and no elder-app page calls `/onboarding/activate`;
    `/invite`, `/qr` and `/activate` stay as they are. **Caveats found in the code, not fixed here:**
    (a) the gateway has no setting for the elder app's address (the admin console builds its claim QR
    from `CONSOLE_ELDER_APP_URL`; `PUBLIC_ORIGIN` only reaches the elder-app container), so the routes
    PR needs a new setting (e.g. `ELDER_APP_URL`) to draw a QR on the server; (b) the `/claim` page
    stores the user id as the app's token, so one-tap sign-in works only under `AUTH_MODE=legacy`,
    where an id is a credential; (c) the `AdminClaimOut` docstring says `/#claim=` but the code and the
    page use `/claim#claim=`. **Owner:** M2 (a); M4 (b, c).

57. **Who may set someone up: a moderator or an admin by USER role (`users.role`, which only an admin
    sets), not "anyone who belongs to a circle".** The first draft said "a signed-in person in at
    least one circle" and the code broke it: `POST /circles/{id}/join` lets any signed-in person join
    any circle by id (role `member`, no invite), `POST /circles` lets anyone create one (and become its
    admin), `POST /circles/{id}/members` lets any member add anyone, and circle invites exist only as a
    contract and a mock (contracts/chat/invites.py), not as gateway routes. The elder app calls create
    and join, so M1 depends on them being open. Membership therefore excludes nobody. **Kept:** the new
    account is always role `elder`; it joins only circles the person is a member of, always as a plain
    `member`; at least one of them is a `group` circle (or the elder would see nobody); 5 setups per
    person per day (from configuration); 429 above that. **Later, not in this PR:** an admin-granted
    flag so ordinary family members can do it (needs a `users` column and a console toggle).
    **How strong the check is (found when the screens were written):** the route reads the role from
    the `users` row, not from the caller's wire role, because in legacy sign-in mode (the elder app's
    own: a person's id is their token) `app/auth.py` builds EVERY caller as an `elder`, so the wire role
    would refuse every moderator who uses the elder app. In that mode the check is therefore exactly as
    strong as the secrecy of the moderator's id, and ids are not secret (`GET /people`, circle members
    and message authors all show them): anyone who has a moderator's id can set elders up as them. It
    becomes a real check only under `AUTH_MODE=jwt`, which the elder app cannot use until its sign-in
    keeps the signed token (`pages/claim.py` stores only the id). **Owner:** M2; **date:** 2026-12-25.

58. **The photo is optional and uploaded after the account exists**
    (`PUT /onboarding/family/{id}/photo`), so a failed upload never loses the setup. It needs
    `photo_consent: true` at setup (else 409). Only the person who made the setup may upload (404 for
    anyone else). The upload cap is 2 MB (`MAX_PHOTO_UPLOAD_BYTES`; the elder app shrinks a photo to at most 1024 px
    before sending it).
    **Owner:** M2.

59. **Who sees a name or photo through these routes:** yourself; people who share a GROUP circle with
    you; and the two people in one family setup. Announcement circles do not count (one-to-many).
    **Caveat:** because joining a circle is open (57), "shares a group circle" is not yet a barrier: a
    person who joins a circle can see its members' names and photos. It becomes one when the gateway
    implements circle invites. `/people` returns an id, a name and a link only. **Owner:** M2 (the
    routes); M1 (circle invites).

60. **`users.photo` holds the stored photo's id, never a path or a URL.** The column exists and nothing
    wrote it before; no new column on `users`. Photos are stored as files under a `profile-photos`
    folder of `MEDIA_STORAGE_ROOT`, not as `media_objects` rows (those are audio, transcribed, and
    deleted after 30 days by `app/retention.py`). **Owner:** M2.

61. **A photo is fetched with a signed link that expires within 48 hours; it is never saved.** An
    `<img>` tag cannot send a Bearer token. The key is an HMAC under `JWT_SECRET` with its own
    `photo:` prefix, and its expiry is rounded to a day so the same photo has the same link all day
    and the browser can cache it. The query parameter is named `key` because the open log-redaction PR
    (#269) hides that name. A wrong, missing, expired or unknown key all answer the same 404. A renewal (`.../claim`) replaces
    an unused, unexpired code and does NOT extend it; once the elder has signed in or the code has
    expired the answer is 409 "ask an admin", so a family member cannot mint a way into an account
    later. **Owner:** M2; **date:** 2026-12-25.

---

## Decisions: a listener's question to the speaker (Week 11 design, 2026-12-11)

Design only: no code, no contract, no migration is in the PR that carries this. It was written from
`app/pipeline.py`, `app/db/models.py::ModerationEvent`, `app/jobs.py`, `app/ws.py`,
`infra/satsang/README.md` and the numbers already measured in this file (#26, #27 and
`infra/ai/GATE_WEEK8.md`); **the brief said the plan's feature text was in the brief, and it was not**, so the
feature is taken as the brief describes it: a listener asks, the question is transcribed, translated into
the speaker's language, ruled on, and shown to the speaker in order. Nothing here is measured on a phone or
with a person. Decisions D1 to D8 answer the brief's items 1 to 8, in order.

**D1. The lifecycle.** `received -> queued -> answered`, with the others as exits. Stored `status`:

| status | meaning | terminal | the speaker sees it |
|---|---|---|---|
| `received` | accepted, its job enqueued in the same transaction (as `start_pipeline` does) | no | no |
| `queued` | ruled ALLOW, in the speaker's language, waiting | no | **yes** |
| `answered` | the speaker pressed "done" | yes | **yes** (greyed) |
| `unanswered` | the satsang ended while it was `received` or `queued` | yes | only if it had been `queued` |
| `held` | any verdict but ALLOW (NUDGE, HOLD), an empty transcript, a wrong-script transcript, an empty pivot | yes | no |
| `blocked` | verdict BLOCK | yes | no |
| `failed` | the job died with no verdict, or the audio was over the limit | yes | no |
| `withdrawn` | the asker took it back while `received` | yes | no |

*Agreed, with two additions:* with fail-closed moderation the speaker sees only `queued` and `answered`, plus
`unanswered` for what they had already been shown. *`processing` is not a stored status:* the job row already
says whether a job is running, and a second write per question for a word nobody reads would be a state to keep
consistent across a crash; the asker's screen says "being checked" for `received`. *Not stored either:*
"skipped": the speaker has one button, so a question they decline to answer stays `queued` and becomes
`unanswered` at the end (reopen if the pilot shows the list clogging). Every move is a guarded
`UPDATE ... WHERE status = <expected>` and a trigger on my table refuses the illegal ones, as `sessions` does,
so a retried job or a late finish cannot move a terminal question. **Why not `held` then released by a person:**
there is no reviewer (D4), so a `held` question is final and the asker may ask again.
**Correction (found writing the contract, PR #206):** the table above says `unanswered` is shown to the speaker
"only if it had been `queued`", but the status alone cannot say that: a question still `received` when the
satsang ends also becomes `unanswered`, and a speaker's list filtered on `unanswered` would show a question
nobody had ruled on, which breaks fail-closed. So the table needs a nullable `queued_at`, set in the same
guarded `UPDATE` that makes a question `queued`, and the speaker's queries show an `unanswered` question only
where it is not null. The mock in #206 already does this (and a test pins it).

**D2. Reuse of the pipeline, without copying and without changing messages.** A `process_question` job
(registered in `app/main.py` like `satsang_reminder`, handler in a new `app/satsang_questions.py`) calls the
same stage helpers as `process_message`. Today `_run_stages` is one 200-line function that mixes AI calls with
writes to `messages`, so what must come out of it is the AI half of each stage, as functions with the same
bodies, in a new `app/pipeline_stages.py`:
- *Already free of `Message`, only move:* `_ai`, `_fail_or_retry`, `_primary_subtag`, `SUPPORTED_LANGUAGES`.
- *Take an `author` or a `message` but use one field, so they get that field as a parameter:*
  `_asr_language_fallback` (uses `author.preferred_language`), `_translate_notice` (same), `_source_language`
  (`message.source_lang`, the author's language), `_hold_if_wrong_script` (split into a pure
  `wrong_script_reason(transcript, language) -> str | None`; the hold stays with the caller).
- *Inline in `_run_stages`, extracted as they are:* `transcribe(session, client, audio, declared_lang,
  stored_lang, subject)` (the try, the one fallback retry and its log line; `subject` is `"message <id>"` so
  the message's log line is the same), `pivot_to_english(...)`, `moderate(...)`.
- *Stay in `pipeline.py`:* every write to `messages`, `message_renderings`, `set_message_status`, `_finish`,
  `_hold_for_pipeline`, `_notify_author`, `_request_delivery`, `_ai_client`, `_target_languages`,
  `build_status_frame` (tests patch and import exactly these names: `_ai_client`, `_request_delivery`,
  `_notify_author`, `_target_languages`, `build_status_frame`), and `_store_pivot_rendering`/`_render_missing`
  (they write the message's rows). The question path writes its own columns (D3, D4).
**How messages are proved unchanged**, in this order, as its own PR merged before any question code:
(1) *first,* on the untouched code, a characterization test over a fixed set of messages (voice declared, voice
undeclared with the ASR fallback, typed, empty transcript, wrong script, NUDGE to a circle, HOLD, BLOCK, a
render failure, a resumed run) with a recording fake AI client, whose golden file holds the ordered AI calls
(method and request), the message and event rows after each stage and the fallback log line, committed with the
SHA it was taken at; (2) the extraction commit must leave that golden and every existing test file untouched
(`git diff --stat` shows only additions under `tests/`) and must show as moves under
`git diff --color-moved`; (3) the existing 1,855 lines of `test_pipeline*.py` run unchanged; (4) one sabotage
(flip the `hint is not None` test in the moved fallback) must turn the golden red, then be restored. *What this
does not prove:* behaviour the set does not exercise, or the real AI services (the fake stands in).

**D3. Translation target.** The speaker's language is `users.preferred_language` of the satsang's
`speaker_user_id`, read when the question clears and stored on the question (`speaker_language`), so it is
fixed then, as renderings are fixed at delivery (M1's answer on #83). The pivot to English always runs, because
moderation rules on English (same as messages, which pivot even English). If the asker's language equals the
speaker's, **the render call is skipped** (as `_target_languages` skips a message's own language) and the
speaker reads the original text; the English pivot is stored beside it either way, so the speaker's screen can
offer "show in English" (#136's idea). If the speaker's language is not one the pipeline renders (not
`en`/`hi`/`te`), the speaker reads the English pivot and is told it is English. One render result per question
means columns on the question row (`text`, `source_language`, `pivot_text_en`, `speaker_language`,
`speaker_text`), not a child table. **A cost to name:** `RenderRequest` has no "text only" flag, so the render
service makes audio for a question the speaker will only read and the audio is thrown away; asking M3 for a
flag is a request, not a change made here (`contracts/ai/` is not mine).

**D4. Moderation of a question.** `moderation_events.message_id` is `NOT NULL`, a foreign key to `messages`
with `ON DELETE RESTRICT`, and its CHECKs and the wire `ModerationEvent` are M4's contract: **it cannot record a
question**, and adding a `question_id` to it would alter M4's shared table and a contract, which is not mine to
do. So my own migration adds `satsang_question_events`, the same columns as `moderation_events` without the
moderator actor (`actor_kind IN ('classifier','system')`), the same CHECKs that apply, `question_id` as a
`RESTRICT` foreign key to `satsang_questions`, and the same append-only trigger (UPDATE, DELETE and TRUNCATE
refused). Every verdict and every system hold is a new row. I write my own insert rather than import
`record_classifier_decision` (it takes a `message_id` and lives in M4's area); the duplication is about thirty
lines and is the price of not touching his file. **Verdicts:** ALLOW queues; NUDGE, HOLD and BLOCK all keep it
from the speaker, and NUDGE is treated as a circle's is (held), because the speaker's answer goes to the whole
community. **M4's console reviews messages only, so these decisions are recorded and nobody reads them yet:**
raised for M4 as a question (a read-only list), not assumed. **What the asker sees when it is held** (reusing
#18's answer): the status and, when the classifier produced one, its notice in the asker's own language;
never the label, confidence, rationale or model; held and blocked read the same to them. For a hold with no
classifier notice (a system hold, a failure: #18's still-open point 1 for messages) I own the wording for
questions: one calm fixed sentence per language ("your question was not sent to the speaker; you may ask
again"), written in the three languages, **unreviewed by a native reader like every other Telugu or Hindi
sentence here.**

**D5. Order.** By **when the elder finished asking, as the server saw it**: the time the question request was
accepted (a voice question's audio is uploaded first and the question request follows at once), not when the
pipeline finished. *Why:* Telugu voice is the slow path (the whole pipeline took 74 to 120 s for a 30 s Telugu
note, Hindi's ASR a fifth of that, #27) and a typed question takes a few seconds, so ordering by finish time
would put every Telugu asker behind everyone else by construction. *The cost, said plainly:* an earlier question
can clear after a later one and appear above it. The speaker's screen therefore never reorders what is already
on it; a late-clearing older question is added by its place and marked "new". **`position` is not a stored
counter.** The order key is `ticket`, a Postgres `GENERATED ALWAYS AS IDENTITY` bigint assigned by the `INSERT`:
two questions arriving together get two different tickets with no lock and no retry (a gap from a rolled-back
insert is harmless, order is all that matters). What the asker is shown ("2 questions before yours") is
computed when read: the `queued` questions with a lower ticket. A UUIDv7 or the timestamp would be a tie waiting
to happen.

**D6. Limits.**
- *Only while the satsang is `live`:* otherwise 409 (`scheduled`: "not yet"; `ended`/`cancelled`: "over"). The
  speaker is not on the air before, and a question asked after has nobody to answer it.
- *One open question per asker per satsang* (`received` or `queued`): a second is 409 until the first leaves
  those states. Each Telugu voice question costs the shared AI host about two minutes (#27), the speaker's
  time is the scarce thing, and a `held` or `failed` question is terminal so the asker is not locked out.
  *Also at most 5 asked per asker per satsang and at most 100 open in one satsang*: **these two numbers are
  judgment for a pilot, not measured**; they are settings, not code.
- *Length:* voice 20 s, stopped by the app; typed text 300 characters; the server refuses the audio over
  256 KiB (about 32 s at 64 kbit/s) because the **client-declared `duration_ms` on `POST /media` is untrusted**
  and the ASR reports the true duration only after it has been paid for; if it then reports over 30 s the
  question is `failed` with the length reason. Typed text is the fast path and skips the ASR.
- *When the satsang ends:* in the same transaction as the end (both `on_publish_done` and the admin's end, in
  `app/satsang.py`) every `received` and `queued` question becomes `unanswered`. A job still running finishes
  its call, finds a terminal status, writes nothing but its audit event, and a job not yet started returns at
  once; no inference is spent on a satsang that is over.
- *A job that dies:* `app/jobs.py` has no way to register a dead-letter hook (`_DEAD_LETTER_HANDLERS` is private
  and fixed), and `jobs.py` is not in my files. So the question routes sweep lazily: any `received` question
  whose `process_question` job is `dead`, or that is older than 10 minutes, becomes `failed` before a list is
  returned (both screens poll, so it runs while it matters). **Alternative, needing the user's yes because it
  touches a shared file outside the allowed list:** an additive `register_dead_letter_handler` in `jobs.py`.
- *Who:* asking works with the elder app's bare-UUID identity (it has no signed token, #32); reading the queue
  and pressing "done" need a signed token and the satsang's own speaker (or a moderator or admin), as key
  rotation does. No user id is ever returned; the speaker sees the asker's display name.

**D7. The delay, and what the screens say.** Two delays, neither small. The elder hears the speaker about 15 s
late (**predicted, never measured on a phone**: `infra/satsang/README.md`, GATE_WEEK10). A question reaches the
speaker after the pipeline, and the measured numbers are **not "several seconds"**: 74 to 120 s whole-pipeline for
a 30 s Telugu note, ASR alone p50 79.9 s (synthetic speech, a shared 16-CPU host, #27); Hindi's ASR 15.7 s; typed
text skips ASR but still pays a pivot, a moderation call and a render (render alone 2 to 43 s there). So no
screen promises a time. *The asker's screen*, in their language, after asking: "Your question has been sent. It
can take a minute or more to reach the speaker, and the speaker may answer a little later. What you hear is a few
seconds behind", then status words only (being checked, with the speaker, answered, not sent). *The speaker's
screen*: each question says how long ago it was asked ("about 2 minutes ago"), and one standing line says that
listeners hear them about 15 s late and questions take a minute or more to arrive, so a question may be about
something said a few minutes ago. **Before any pilot, measure ask-to-appears-on-the-speaker's-screen end to end,
for typed, Hindi and Telugu questions, on the real stack, and write the number here;** the 74 to 120 s above is
the only evidence today and it is old.

**D8. How the speaker's screen refreshes: polling.** `GET /sessions/{id}/questions?since=<ticket>` every 5 s
while the page is open, and `GET /sessions/{id}/questions/mine` every 8 s for an asker with an open question.
*Why not the WebSocket:* `app/ws.py`'s manager is in memory in one process and delivers `FrameType` frames
defined in `contracts/chat/envelope.py`, a shared contract file that is not mine (a new frame type is a shared
contract change); the speaker has no page of their own yet (the admin page, #47, is a plain page that holds no socket) and
the elder app has no WebSocket for satsang at all; and at pilot size (one speaker, tens of questions) a
request every 5 s is nothing. The 5 s adds to a pipeline that takes a minute or more (D7), so it is not what the
asker waits for. *Reopen if:* more than one speaker or more than a few hundred askers, or if the poll is seen to
matter in the measurement D7 asks for.
**Correction (found building the screens, PR #209):** `since=<ticket>` cannot drive the refresh. A ticket is
given when a question is asked, but questions finish processing in any order, so a slow one with a lower ticket
than the last one seen would never be fetched. The speaker's page reads the whole queue every 5 s. The route
still accepts `since`. *Reopen if:* a queue grows past what one request should carry; a cursor must then follow
`queued_at`, not the ticket.

**Not decided here, owner:** the contract shape (new payloads in `contracts/chat/satsang.py` and the mock, its
own PR first; whether it bumps `CONTRACTS_VERSION` is the user's call, as on #199), M2; the migration (two new
tables, one head, re-pointed onto whatever `main`'s head is when it is written), M2; a read-only list of
question verdicts in the console, M4; a text-only render flag, M3; the Telugu and Hindi wording and a native
read, the user; the speaker's sign-in for the queue (#32), M1.
**Week 11 phase 8 (2026-12-12): what the question screens and their gate left open.** The gate
(`infra/satsang/GATE_WEEK11.md`) is **FAIL**: no real speech, translation or moderation has run on a question.
(a) **D8 is amended:** the speaker's page reads the whole queue, not `?since=<ticket>`. Questions do not finish in
ticket order (a typed one skips the speech step), so a cursor at the highest ticket seen would never fetch a slower,
earlier one. The route still takes `since`; no caller should use it as a cursor. (b) The speaker signs in by pasting a
token, which no real speaker will do comfortably. (c) A Hindi asker's words are Hindi but the rest of the listen
screen is English. (d) A phone that records only MP4 (iPhone below iOS 18.4, expected, not tested) cannot ask aloud,
and there is no typed-question box on the screen although the route takes text. (e) The ask-to-appears time D7 asks
for is still unmeasured. **Owner:** M2, Week 11; (b) to (d) need the user's call before a pilot.
**Update 2026-12-21 (e):** measured on a test stack with the real models (`infra/satsang/GATE_WEEK11.md`): a spoken
question of 3 to 4 s reached the speaker's page 12 to 14 s after the button was released (45 s for a 6 s clip, stage
split not logged), a typed one 6 s after it was asked; a lightly loaded shared host, synthetic speech, headless
Chrome. Not a phone, not a person, not under load. Two things it found: the question job calls the render service
even when the speaker's language is `en` (so a render outage fails every question; skipping it for `en` is a small
change in `satsang_questions.py`, not made), and the per-asker limit of five counts failed, blocked and held questions.
48. **An elder cannot ask for one satsang, only for the list; "ended" is inferred.** There is no
    `GET /sessions/{id}` for a listener, and the list leaves a satsang out the moment it ends, so the
    listen screen says "ended" when a satsang it saw live (or was playing) leaves the list, and "not
    on the list" for an id it never saw. Up to 12 seconds can pass between the end and the words.
    A single-satsang route that answers `ended` and `cancelled` too would make both exact; it is a
    contract change (its own PR, mock first), so it is not made here. **Owner:** M2, Week 10 (the decision is the user's).

**Week 10 phase 3 update (2026-12-12), on #51 (the reminder reaches no phone).** *Closed in code:* a service worker,
a "Remind me" button, `/push*` in Caddy, a tap address, and a time-to-live (every push had 0, so a sleeping phone
lost it). Also closed the same day: the listen screen
shows the reminder's words and plays its sound. *Still open:* (a) no push has been seen arriving from the job: the only browser tried had no connection to
Google's push service (`GATE_WEEK10.md`, update); (b) nobody has heard a spoken reminder (the
browser check used a test tone); (c) an iPhone only takes web push from a site on the home screen, and the
app has no manifest; (d) the message pushes now wait 24 h for an unreachable phone. **Owner:** M2; (c) with M1.

## Decisions: festival and event calendar (Week 14 design, 2026-12-26)

62. **An event is one date, with an optional start time and place; no yearly repeat.** Most festivals
    follow the lunar calendar and move each year, so an admin enters each one. Dates and times are
    Asia/Kolkata. **Owner:** M2; **date:** 2026-12-26.

63. **An event is for everyone, or for one circle** (then only its members see it or are reminded).
    **Caveat (see 57):** any signed-in person can join any circle by id today, so "members only" is not
    yet a wall. **Owner:** M2; M1 for circle invites.

64. **Titles are typed by the admin per language (English required, Telugu and Hindi optional) and are
    never machine-translated.** The Week 8 comparison turned "satsang" into "chess"
    (`infra/ai/mt_compare/README.md`). A missing title falls back to English and the admin page warns.
    **Owner:** M2.

65. **The spoken reminder is one short English sentence written by the admin**, translated and spoken by
    the render service. It cannot speak a typed Telugu sentence (M3's contract). This is the same
    English-to-Hindi step that made the "chess" error, so the admin **reads and listens to every
    language before publishing**; a draft is never seen or sent. Publishing with audio missing needs
    `accept_missing_audio`. English has no audio. **Owner:** M2.

66. **One reminder per event, by default at 6 pm the day before**, before the usual quiet hours (which
    start at 20:00, `app/push.py`). The admin can change it; a time after the event's day is refused
    (422). When the date changes, a default time follows it; a chosen time stays. **Owner:** M2.

67. **Changing a published event returns it to draft until it is published again**, because "tomorrow"
    may no longer be true. **Consequence:** until then elders do not see it at all. A patch that changes
    nothing leaves it published. Once the reminder has gone out the event can only be cancelled.
    **Owner:** M2.

68. **A cancelled event stays visible, marked cancelled.** So an event that was ever published is
    cancelled, not deleted: `DELETE` is for never-published drafts only, and cancelling a
    never-published draft is refused (delete it). This is narrower than "delete drafts": without it, an
    edited event (a draft again, 67) could be deleted and would silently vanish. **Owner:** M2.

69. **Only site admins write, with a signed token** (`require_admin`, `app/admin_org.py`), as for
    Thought for the Day. **Owner:** M2.

70. **The API is `/events` and the elder page is `/calendar`.** The proxy sends `/events*` to the
    gateway, so a page at `/events` could never open. The Caddy route comes with the gateway routes.
    **Owner:** M2.
51. **The reminder cannot reach a phone, and nothing plays its audio.** `satsang_reminder` pushes to users who have a
    push subscription, but the elder app has no service worker and never calls `POST /push/subscribe`, and Caddy leaves
    `/push*` unrouted on purpose (the Caddyfile comment says so). The only subscriber path is the Week 3 manual harness.
    With no subscribers the handler renders only the English source text: no Telugu, no Hindi, no audio. And the audio
    that is made sits behind `GET /sessions/{id}/reminder/audio`, which needs an `Authorization` header: no screen
    calls it, so a person can hear it only through `curl`. Found 2026-10-16 while preparing the rehearsal; the Phase 2
    tests, which seed subscriptions, could not show it. **Owner:** M1 (the push client, `/push*`), M2 (a way to play it).
52. **The listener's screen probably cuts off the end of a discourse.** The done hook ends the satsang when the speaker
    stops; the listener's list refresh sees `ended` within 12 s and `after_load` then stops the player at once, but the
    stream is 10 to 15 s behind live, so the last seconds are never heard. **A prediction** from the code and one
    headless run (audio ran out about 10 s after a clean publish ended; that listener joined at the start, so it is a
    floor), **not yet seen on a phone** (REHEARSAL.md step 8). The fix would be a separate PR: on `ended`, let the player
    run until it stalls. **Owner:** M2.

**Week 10 phase 3 update (2026-12-12), on #51 (the reminder reaches no phone).** *Closed in code:* a service worker,
a "Remind me" button, `/push*` in Caddy, a tap address, and a time-to-live (every push had 0, so a sleeping phone
lost it). Also closed the same day: the listen screen
shows the reminder's words and plays its sound. *Still open:* (a) no push has been seen arriving from the job: the only browser tried had no connection to
Google's push service (`GATE_WEEK10.md`, update); (b) nobody has heard a spoken reminder (the
browser check used a test tone); (c) an iPhone only takes web push from a site on the home screen, and the
app has no manifest; (d) the message pushes now wait 24 h for an unreachable phone. **Owner:** M2; (c) with M1.
## Decisions: the speaker's translated cards (W12-0, Week 12 design, 2026-12-21)

Design only: no code, contract or migration in the PR that carries this. Written from `contracts/ai/render.py`,
`contracts/ai/pivot.py`, `infra/satsang/README.md`, `app/satsang.py`, `app/ws.py`, the listen page and the numbers
below. **The brief said the plan text was in it; no plan text about cards is in the brief or the repository**, so the
feature is taken as the brief describes it: the satsang's speaker (or an admin) sends a short **card** (a quote, a
word) while the satsang is on, and each listener sees it in **their** language within seconds. Nothing here is measured
on a phone or with a person. W12-1 to W12-9 answer the brief's items 1 to 9, in order.

**What was measured for this** (the real services on a throwaway stack on the shared server, 21 Dec; not a phone; each
AI service capped at 4 CPUs; host load about 1.5):

| What | Result |
|---|---|
| `render`, a 62-character card | Telugu 1.4 to 1.6 s, Hindi 1.3 to 1.4 s, **both 2.5 to 2.9 s** (languages are rendered one after another) |
| `render`, a 254-character card | Telugu 3.8 to 4.2 s per language, **both 7.7 to 8.0 s** |
| `render` for English | 0.0 s: the text comes back unchanged, marked text only (no English voice) |
| `render`'s audio | always made, 6 to 7 s of speech for the short card, 17 to 20 s for the long one; **no text-only flag** |
| `pivot` (Telugu or Hindi to English), typed text | 0.4 to 1.0 s |
| the real classifier, one check | 5.2 to 6.3 s (13.7 s for the first of a run); it **blocked a paraphrase of Gita 11.32** (`E_HARMFUL`, 0.95); it has no exemplars |
| a plain authenticated read of one satsang | median 7.3 ms; fine up to 15 at a time (62 to 92 requests/s); **at 16 at a time the gateway stalled** (140 of 160 timed out; the database log shows idle-in-transaction terminations; the default pool is 15) |
| the delay from the speaker to a listener | about 15 s, **predicted**, never measured on a phone (`infra/satsang/README.md`) |

**W12-1. Who may post, and when.** The satsang's speaker (`speaker_user_id`) and **admins**; not moderators. Key
rotation allows moderators too (`_PRIVILEGED`), but a card is text in the speaker's name put in front of everyone; a
moderator's job is to judge other people's messages. Anyone else: 403; an unknown satsang: 404 (as for the key).
*Preparing is allowed before the satsang starts; showing is not.* A card sent while the satsang is `scheduled` or `live`
is stored and rendered at once (`preparing`, then `ready`); nothing reaches a listener until the speaker **shows** it,
and showing is refused (409) unless the satsang is `live`. A speaker with quotes planned has them ready, and a card
typed live pays its 1.4 to 8 s of render in the background. `ended` and `cancelled`: no new card and no show (409). **At
the end, whatever card is up is cleared in the same transaction** that ends the satsang (both `on_publish_done` and the
admin's end, as questions are in D6), so a listener who opens the page afterwards sees none. Cards are kept with the
satsang for the speaker's and admins' history and for the audit; they are not deleted. States: `preparing`, `ready`
(or `failed`, with the languages that did render still usable), `shown`, `cleared`.

**W12-2. Source language, pivot, render.** The card carries `source_language`, defaulting to the speaker's
`preferred_language`, read when the card is made and stored on it. `en`: no pivot, the text is the English. `hi` or
`te`: **pivot first** (0.4 to 1.0 s), then render. Typed text matters here: it is the speaker's own script, not
speech recognition's guess (the same Telugu typed translated correctly where the spoken version did not, GATE_WEEK11).
Then, per listener language: **the speaker's own language gets the original** (no render, no audio: they hear the
speaker), **English gets the pivot** (render's `en` is a pass-through; the call is skipped), **every other renderable
language** is rendered. A source language the pipeline cannot pivot (`LanguageCode` is only `en`, `hi`, `te`; a Sanskrit
verse, Tamil) is **shown as typed to everyone, with a plain note that it is not translated**: refusing it would turn away
the most likely card. The English pivot is stored and shown to the speaker in the preview, the only check a speaker who
cannot read Telugu has on what listeners will read.

**W12-3. Audio, and render being slow.** **Offered, on a tap, never played by itself.** Reasons: render makes the audio
whether wanted or not (no text-only flag; asking M3 for one is a request, not a change made here), so it costs nothing
more; but nobody has judged the Piper Telugu and Hindi voices (robotic; `GATE_WEEK11`), and a voice starting over the
live stream is the most confusing thing a card could do. The button is large and in the listener's language; while the
quote plays the page lowers the stream to about a fifth and restores it after (testable in headless Chrome; what a
phone's operating system does is not observable from a page). A rendering marked text only (`degraded`) shows no button
(`contracts/chat/README.md`: "show the text and hide the play button"); English never has one. Storage: a short card's
audio is about 300 KB per language, a long one about 900 KB; 20 cards in two languages is under 40 MB, kept and deleted
with the card. *"Show first in the speaker's language, then swap in each translation" is a fallback, not the design:*
the measured render is 1.4 s to 8 s and the card is held back by 15 s (W12-6), so normally every language is done before
the card is visible. If one is not (a slow or failed render), the listener sees the **source-language text with a quiet
"translating..."** and the translation replaces it on a later poll; **if render is down the card stays in the source
language, marked degraded**, as the reminder and the messages do. **A design that only works if render is fast is not
a design**, and this one does not.

**W12-4. Which languages.** **Every renderable language except the source's, always.** There are only two to render
(Telugu and Hindi), so the worst case is two renders: 2.5 to 2.9 s for a short card, about 8 s for the longest allowed.
"Only languages someone is actually listening in" would save one render and needs presence the gateway does not have (a
listener holds no socket; the stream goes straight through nginx): the poll in W12-5 could provide it, at the price of
tracking. Rendering both always gives every late joiner their language at once and has no state to get wrong.
**Reopen if** a third language is added: each one adds 1.4 to 4 s, and then "languages polled in the last 5 minutes,
the rest on first request" becomes worth building.

**W12-5. Delivery: polling.** The app's one WebSocket is opened in `elder_app.py` (M1's, `new WebSocket(WS_URL + "/ws...")`)
and its frames are handled there; a new frame type is a shared contract change (`FrameType` in
`contracts/chat/envelope.py`) and an edit to M1's file. `app/ws.py`'s manager is in memory in one process, and a
listener who was disconnected misses a frame and must read anyway; the listen page holds no socket and re-reads the list
every 12 s. At pilot size (assumed, not measured: 50 listeners in one satsang):

| Option | Cost at 50 listeners | Verdict |
|---|---|---|
| a per-session WebSocket opened by my listen script | 50 held sockets on an in-memory, single-process manager, a new route, token handling, reconnect logic, **and the poll is still needed for reconnects**: two code paths | no |
| Server-Sent Events | 50 held connections; whether Caddy streams them unbuffered is untested; reconnect logic; at a 15 s hold it buys nothing | no |
| **polling `GET /sessions/{id}/captions/current` every 4 s, jittered +-1 s, with an `ETag` (304 when nothing changed)** | about 12.5 requests/s, about 0.1 in flight at a time (a read takes about 7 ms here), no state | **yes** |

The numbers say where the danger is: **the gateway stalls above 15 requests at once**, so the poll must be one short
query, no second database session, no call out, jittered and backed off, and a *synchronised* burst (every phone
reconnecting after a network drop) is the case to fear, not the steady 12.5/s. "Within seconds" comes from the
hold-back, not the poll (W12-6): the poll adds at most 4 s, inside the 15 s. The response says how many seconds until
the card is visible (`visible_in_s`), so no clock has to agree with the server's. The shape is the one a pushed frame
would carry, so a later push changes the transport and nothing else. **Reopen if** one gateway process must serve more
than a few hundred listeners at once, or the pool limit is fixed and a push is wanted for its own sake.

**W12-6. The stream delay: hold the card back.** A card becomes visible at `shown_at + CARD_DELAY_S` (a setting, **15 s
by default**), computed on the server so all listeners agree. A card shown at once arrives 15 s before the words it
quotes are heard, while the speaker is still on the last point; an elder would read it, not understand it, and look away
by the time it is explained. Held back, it appears as the words arrive. The speaker's own screen says when listeners will
see it ("in 15 s, at 14:03:22") so the wait is never a surprise. Render time hides inside the hold (at most about 8 s
measured). **The 15 s is a prediction** (`infra/satsang/README.md`, one run of `ffmpeg` as the listener, never a phone);
REHEARSAL step 9 (#175) measures it, and the setting is changed to what it finds. A listener some seconds off is
harmless; one 15 s off is the confusing case.

**W12-7. Late joiners and how long a card stays.** `GET /sessions/{id}/captions/current` returns the current card in
the caller's language, or none. A card stays **until the next card replaces it, the speaker clears it, the satsang ends,
or 120 s after it became visible** (a setting: judgment, not measured; about the time to read 200 characters at an
elder's pace with margin). A quote answers a moment in the talk; one left up for an hour misleads. A listener who
joins inside the window sees it at once with its remaining time, no hold-back (the hold-back is for those already
hearing the words); after the window, nothing. **Clearing is immediate on the server** and reaches a listener at their
next poll, at most about 5 s later.

**W12-8. Moderation: no, as a decision.** A card does **not** go through the classifier. (1) The author is the satsang's
own speaker or an admin, signed in and accountable, unlike a peer's message. (2) The measured cost: 5 to 6 s per check
(13.7 s for the first), one at a time, the slowest stage in the card's path. (3) **The measured error**: the real
classifier blocked a paraphrase of Gita 11.32 as `E_HARMFUL`, 0.95. A blocking check would silence a speaker quoting the
Gita mid-discourse, and the policy has no exemplars (the service says it is not fit for the pilot). (4) It judges English;
a Telugu card would be judged through the pivot, and a mistranslation would pass anyway. What stands in its place:
**preview** before show (what listeners will see, and the English), a **clear** button for the speaker and any admin,
every card **recorded** (who, when, text, languages, shown and cleared, as `admin_actions` is), the limits in W12-9, and
posting restricted to the speaker and admins. **Reopen if** a guest or less trusted speaker role appears, a card is ever
pulled after listeners saw it, or the classifier has exemplars and a measured false-block rate low enough to trust. The
upgrade then is a **non-blocking** check that flags to admins after the card is up, not a gate.

**W12-9. Limits.** *Length:* **200 characters** (the longest card measured, 254, took 3.8 to 4.2 s per language and
7.7 to 8.0 s for both; 200 is about 3 s and 6 s, inside the 15 s hold, and about eight lines in large type on a phone;
a typed question allows 300). *Rate:* at most one **show** every 10 s (a card needs reading time and replaces the one
before); at most one **new card** every 5 s per speaker (renders run one at a time on a shared host); at most 20 cards
waiting (`preparing` or `ready`) and 60 shown in one satsang. **The numbers are judgment for a pilot, not
measurements, and are settings, not code.** Text only: whitespace-trimmed, empty refused, control characters removed,
never rendered as HTML (the page uses `textContent`).

**Not decided here, owner:** the contract (`CaptionCardCreate` for the poster, a separate `CaptionCardOut` for the
listener, no user ids; its own PR with the mock first; it takes the next free `CONTRACTS_VERSION` when it is written,
M2), the two tables and the migration (one head, M2), the listen page and the speaker's box (my files, M2), a text-only
render flag (M3), the Telugu and Hindi words on the screens and the Piper voices (a native reader, the user), the stream
delay on a phone (#175 step 9), and **the gateway's stall at 16 concurrent requests** (shared code in `app/db/base.py`
and the auth dependency, not mine; found while measuring this, and reported in `GATE_WEEK11.md`).
## Week 12 gate: what the speaker's cards leave for you (2026-12-24)

The gate (`infra/satsang/GATE_WEEK12.md`) is **PASS WITH A QUALIFIER**: real translation and voice, headless
Chrome, no phone, no native reader. It found and fixed one defect (a card's take-down and replacement were not
held back by the stream's delay). What it leaves open, each needing your call:

(a) **A card made while render was down is never translated afterwards.** It stays in the speaker's own words
until it expires and the speaker must make it again. Retry on its own when render returns, or leave it to the
speaker? (Retrying risks a translation appearing late, in the middle of a different card.) (b) **A verse is
translated like any text, and one was translated wrongly** ("fruit of action" became "fruits" in Telugu). The
speaker's box shows the English the translation was made from, but the listener sees only the Telugu. Options: a
warning in the box when a card looks like scripture; or marking "another language" (shown as typed) the habit for
verses. Needs a Telugu and a Hindi reader's view of how often this happens. (c) **Who showed or cleared a card is
not recorded** (W12-8 asked for it): it needs admin-action kinds that M4 owns, so it is not made. (d) **The poll
is every 4 s**, so a card reaches a listener 2.6 to 7.5 s after the 15 s delay; faster costs reads: measured
afterwards (`infra/satsang/LOAD_WEEK12.md`), 60 listeners polling every 4 s are 14 requests a second on one gateway
(median 14 ms, no errors, about 13% of its capacity), so a faster poll is affordable; the earlier "stalls above about
15 at once" was not reproduced there, and WebSockets, uploads and the AI pipeline were not in that test. (e) **Moderators cannot make cards**
(W12-1, decided); not tried in a browser. (f) **The 120 s lifetime and the rate limits** (one show per 10 s,
one new card per 5 s, 20 waiting) are judgement, not measured. **Owner:** M2, Week 12; (a), (b), (c) and (e)
are the user's call.
## Decisions: the Pranam Wall (Week 15 design, 2026-12-29)

The design came with the Week 15 brief, as D1 to D10. It was checked against the code on `main` (`c6b6b2b`)
before being written here; where the code cannot do what the brief says, the entry says so. Shapes:
`contracts/chat/pranams.py`. Numbering starts at 71 because the unmerged Week 12 to 14 branches reach 70.

71. **D1. A pranam is a voice response of 1 to 15 seconds to an announcement, not a message.** Voice only, no
    typing. Its own table, never in a chat, no replies. An "announcement" is what `publish_announcement`
    (`app/admin_org.py`) makes: a text message in a circle of kind `announcement`. As the weekly digest does
    (`app/digest.py::_announcements`), only text ones are listed, so a voice note posted into such a circle gets
    no wall. **The 15 seconds cannot be fully enforced:** `POST /media` takes the recording's length from the
    client, optionally, and never measures it. So the contract requires a declared length of 1 to 15 s, the
    gateway refuses audio over 256 KiB (about 32 s at 64 kbit/s, as for satsang questions) and the page stops
    at 15 s. A hand-made request can still send a longer clip within that size. Taken on the recommendation in
    the Week 15 code reading; **reopen** if the gateway comes to measure audio.
72. **D2. A person approves every pranam before anyone else hears it.** The pipeline (transcribe, pivot,
    moderate) runs first and only advises: its verdict never puts a voice on the wall and never refuses one.
    Why: in the Week 11 gate's run with real models a spoken off-policy question was garbled and not blocked,
    and a paraphrase of Gita 11.32 was blocked (`infra/satsang/GATE_WEEK11.md`, "Update 2026-12-21"). The wall
    plays the voice, not the transcript.
73. **D3. A failed model never loses an elder's voice.** If the AI services are down the pranam still reaches the
    moderator, marked "not checked by the computer". `app/jobs.py` has no hook for a job that dies, so a pranam
    left `received` with a dead or overdue job is swept to `waiting`, as satsang questions are swept.
74. **D4. The tile plays the original voice.** A line of text in the reader's language appears under it only if
    the moderator says the words are right: approval is "voice only" or "voice and words". **The limit:** the
    moderator checks the transcript and the English; nobody checks the other translations.
75. **D5. Members of the announcement's circle respond and listen; nobody else, not even by id** (a 404, as
    satsang questions answer a stranger). One exception: a moderator or admin reviewing need not be in the
    circle.
76. **D6. One announcement sent to all circles is one card and one wall** for a reader who is in several of its
    circles. The copies are matched as the digest matches them: same author, text and time (the copies are
    written in one transaction, so their times are identical). A reader hears a voice when **its author and the
    reader are both in some circle that got the announcement**, whichever copy the pranam was posted to. The
    brief said "only voices from circles they are in" and did not settle a pranam posted to one copy by someone
    who is also in another; this reading was taken on the recommendation in the Week 15 code reading.
77. **D7. One live pranam** (received, waiting or shown) per person per announcement, counted across its copies.
    Taking it back, or having it declined or removed, allows another. At most 10 a day per person, a "day" being
    the last 24 hours and counting every pranam made in it, whatever became of it.
78. **D8. Calm by design.** No counts, no likes, no ranking, no notifications. Newest first.
79. **D9. The 30-day voice rule applies.** The recording is swept like every other (counted from upload), and
    the tile then leaves the wall.
80. **D10. A tile shows a name, never an id.** A person still called "Test Elder" (the legacy sign-in's
    placeholder in `app/auth.py`) is shown as "A devotee".

**States.** `received` (being checked), `waiting` (for a person), `shown`, `declined`, `removed` (was shown,
taken down), `withdrawn` (by its author). An elder is told only four things: being checked, on the wall, not put
on the wall, taken back. **Decline and remove reasons** are a short fixed list, chosen here because the brief
asked for one and did not name it: cannot be heard clearly; not a pranam; hurtful; gives private details;
other. The elder is not told which.

**Open.** Nothing stops a moderator approving their own pranam: the brief did not say, and refusing it would
strand the only moderator's own pranam in a small pilot. `is_mine` is on the review item so the console can
say so. **Owner:** the user.
