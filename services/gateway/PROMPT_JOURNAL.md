# Prompt Journal — services/gateway/, one session

Covers the session that built the gateway skeleton, health checks, auth
stubs, the WebSocket echo endpoint, and typed configuration, in that order.
Written for a report on AI-assisted engineering — corrections and mistakes
are recorded here deliberately, not smoothed over.

Note: the skeleton phase happened in an earlier session, not this one — it's
referenced below for context but not detailed, since it isn't part of this
session's transcript.

## Phase: skeleton (prior session, referenced only)

Not part of this session's transcript in detail. `app/main.py` and the
FastAPI app object already existed at the start; this session's phases build
on top of it.

## Phase: health check

**Asked for:** `GET /health` (liveness, zero dependencies, instant) and
`GET /health/ready` (readiness, `{"status": ..., "checks": {...}}`), tests
first, with a specific test proving `/health` cannot perform network/DB I/O.

**Produced:** `tests/test_health.py` with three tests, then `app/main.py`
routes. First draft of the dependency-free test used a module-level
`client = TestClient(app)` and monkeypatched `socket.socket.connect` globally
inside the test.

**What was wrong:** on this Windows/Git Bash setup, `TestClient` used outside
a `with` block builds a fresh `anyio` portal — and the OS-level socketpair
that requires — on every single request. The global socket patch broke that
internal plumbing, so the test failed with `AssertionError: /health must not
perform network or socket I/O` even before any route existed, for a reason
that had nothing to do with the handler under test. Caught by inspecting the
first failing-test run before implementing anything, per the tests-first
workflow the user required. Fixed by switching to a `client` fixture that
enters `TestClient(app)` as a context manager (which reuses one portal across
requests) before applying the monkeypatch, so the patch only catches I/O the
handler itself attempts.

**Decided differently:** none — the fix was accepted as proposed once
explained.

## Phase: auth stubs

**Asked for:** `app/models.py` (`User`), `app/auth.py` (`get_current_user`
stub, `require_role` factory), wired into `/me` and a demo
`require_role("moderator")` route. Explicit constraint: no real JWT
verification, no password handling, no user database — a correctly-shaped
seam for someone else to fill in next week.

**Produced:** tests first (`tests/test_auth.py`), confirmed failing on
`ModuleNotFoundError` (module didn't exist yet), then the models/auth/route
implementation.

**What was wrong:** `ruff check` flagged `B008` (flake8-bugbear) on every
`Depends(...)`/`require_role(...)` default — five errors. This is a known
false positive against FastAPI's own dependency-injection idiom, not a real
defect; rewriting the DI pattern to dodge the linter would have made the code
worse. Fixed via ruff's documented allowlist
(`tool.ruff.lint.flake8-bugbear.extend-immutable-calls`) in `pyproject.toml`
rather than restructuring the routes.

**Decided differently:** none on substance. The user did ask, afterward, for
the DI reasoning to be explained back rather than just asserted — a check on
understanding, not a code correction.

## Phase: WebSocket echo — the reject-path finding

**Asked for:** `/ws` route, token via `?token=` query param (browsers can't
set custom headers on a WS handshake), reusing `get_current_user`'s logic
rather than duplicating it, `ConnectionManager` (in-memory,
`dict[user_id, set[WebSocket]]`), disconnects treated as normal control flow.
Tests first, as with the earlier phases.

**Produced:** `app/auth.py` refactored to extract `user_from_token(token)` as
the single stub implementation shared by `get_current_user` (HTTP,
Authorization header) and the new WS route (query param) — one auth
implementation, not two. `app/ws.py` with the route, manager, and a
close-before-accept rejection sending code 1008 for a missing token.
`tests/test_ws.py` asserted `WebSocketDisconnect` with `code == 1008` on the
missing-token path, and passed.

### Finding 1 — the test asserted 1008; a real browser saw 1006

The user manually verified in a real browser (explicitly requested, because
`TestClient` never exercises an actual HTTP upgrade handshake) and reported a
disagreement: the reject-path test passed asserting `1008`, but the browser
console showed `Error during WebSocket handshake: Unexpected response code:
403` followed by `CLOSED 1006`.

**Root cause, confirmed by reading the installed package source, not just
asserted:**

- `app/ws.py` called `websocket.close(code=1008)` without ever calling
  `websocket.accept()` first.
- Starlette's `WebSocket.close()` just forwards `{"type": "websocket.close",
  "code": 1008, ...}` as a raw ASGI send; its state machine allows a close
  before an accept with no special handling of the code.
- Uvicorn is what actually terminates the connection at that point. Its
  `asgi_send` handler
  (`uvicorn/protocols/websockets/websockets_impl.py`), when the app's first
  send is `websocket.close` (handshake never started), hardcodes the HTTP
  response to `403 Forbidden` and never reads `message["code"]` — the 1008 is
  discarded, not transmitted anywhere. This is structural: RFC 6455 close
  frames only exist after the `101 Switching Protocols` handshake completes,
  and since `accept()` was never called, uvicorn can only reject at the plain
  HTTP layer.
- A real browser reports any handshake-layer failure (non-101 response) as
  `onerror` then `onclose` with code `1006` — the spec-mandated generic
  "abnormal closure" code, which deliberately hides the real HTTP status from
  JS.
- `TestClient`, by contrast, reads the raw ASGI message stream in-process
  (`message.get("code", 1000)` in `starlette/testclient.py`) rather than
  going over a wire protocol, so it faithfully reported the `1008` that was
  never actually deliverable to any real client. The test was asserting on an
  ASGI-internal value, not observable behavior.

**Why it matters:** the user's Week 3 task is offline-queue/reconnect logic
for elders on unreliable rural mobile networks. Reconnect logic needs to be
able to tell "your token is bad, stop retrying and re-authenticate" (1008)
apart from "the network dropped, keep retrying with backoff" (1006). Under
the original close-before-accept design, both cases were indistinguishable
1006 to any real client — a client with an expired token would retry forever
against a server that would never accept it.

**Decided differently — by the user, with two options presented:** the user
was given the trade-off directly (reject pre-accept, always ambiguous 1006;
vs. accept-then-close(1008) with a reason, briefly accepting an
unauthenticated socket) and chose accept()-then-close(1008, reason=
`"missing_or_invalid_token"`) explicitly because of the Week 3 reconnect
requirement — not a default the assistant picked unprompted. Implementation
followed only after that explicit confirmation; the test was rewritten to
assert what a real client observes (the `with` block now enters successfully,
since the handshake completes, and the disconnect+code+reason surface on the
first `receive()` instead of on connect). Re-verified against a real browser
afterward: `CLOSED 1008 missing_or_invalid_token`, matching the test.

This was caught **only** by manual browser verification. Nothing in the
automated test suite would have surfaced it — `TestClient`'s in-process ASGI
transport cannot see the difference between a real close frame and an
HTTP-layer handshake rejection, because it doesn't use HTTP at all.

### Finding 2 — a stray uvicorn process outlived a Git Bash kill

While verifying `/ws` in a real browser, a server was deliberately left
running across turns (`.venv/Scripts/python.exe -m uvicorn ...` launched via
Git Bash's `&`, reported by the shell as job PID `467`). On the next turn,
the mandated pre-boot port check (`Get-NetTCPConnection -LocalPort 8000` in
PowerShell, run per the user's standing instruction to verify port 8000
before any boot check) found the port still held by an actively **listening**
process — under OS PID `11024`, not `467`.

**Root cause:** on this Windows/Git Bash setup, the PID a background job
reports via `$!` is not reliably the same number Windows/PowerShell will
report for the same underlying process. A `kill 467` issued from Bash — had
one been attempted, or had this been trusted as "the server is stopped"
without an independent check — would very likely not have terminated PID
`11024`, the process actually holding the socket. The port-check step run
that turn used PowerShell's process list to find and terminate the real PID
directly (`Stop-Process -Id 11024`), not Bash's job tracking.

No incorrect "boot check passed" was actually reported to the user in this
session — the stray listener was caught and killed before the next boot
attempt, because the port-was-verified-free step was mandatory before every
boot check, per explicit instruction given at the start of this session. But
the underlying condition — a Bash-reported PID diverging from the real
Windows-level PID holding a port — is exactly the failure mode that
instruction exists to prevent: without an OS-level check independent of
Bash's own job control, a later boot check could silently validate a
leftover process from an earlier turn (running old code) rather than the
process just started.

**This isn't hypothetical — it already happened once, in the earlier
skeleton-phase session.** A boot check there reported success, but it was
reaching a stray uvicorn process left running from a previous run, not the
freshly rebuilt venv the check was meant to verify. It was only caught the
following turn, when a port check found the leftover listener still on port
8000. The check had gone green; the thing it was actually talking to was
stale. This session had no repeat of that, specifically because the port
check was made mandatory before every boot check as a direct result. The
general point, stated plainly: a passing check proves the thing you
measured, not the thing you wanted — the discipline is to ask what a check
actually exercised, not just whether it went green.

**Decided differently:** none required a decision from the user — this is a
process-hygiene fact recorded here because the user asked for it explicitly
as a named finding, not because it changed any code.

## Phase: settings

**Asked for:** `app/config.py` (`pydantic-settings`), required
`DATABASE_URL`/`JWT_SECRET` with no default, fail loudly at startup (not
lazily at request time) if either is missing, `.env`/`.env.example`, wired
into `app/main.py` (log level, CORS), README note on Docker service-name
networking. Tests first for the loud-failure behavior specifically.

**Produced:** `tests/test_config.py` (missing-required-vars test using
`_env_file=None` + `monkeypatch.delenv` to isolate from the real developer
`.env` sitting in the same directory), confirmed failing on
`ModuleNotFoundError`, then `app/config.py`.

**What was wrong:** the `.env.example` draft documented `CORS_ORIGINS` as
comma-separated (`http://a.com,http://b.com`), which is the natural format to
hand-write. `pydantic-settings` defaults to JSON-decoding list-typed env
vars, so a comma-separated value raised `SettingsError` /
`json.decoder.JSONDecodeError` at construction — confirmed by running it
directly, not assumed. Fixed with the documented `NoDecode` +
`BeforeValidator` pattern so the field parses the comma-separated form the
`.env.example` comment actually promises.

**Decided differently:** none on substance — caught before it reached the
user as a claim, verified with a direct interpreter check before writing the
fix.

Separately, `get_settings()` is called at **module level** in `app/main.py`
(import time), not inside a request handler — this is what makes "fail
loudly at startup" true rather than "fail loudly the first time some route
needs config." Verified directly: booted the real app with `.env` present
(200 on `/health`), then renamed `.env` away and re-ran the same boot
command, which crashed on import with a `pydantic_core.ValidationError`
listing both missing fields by name, exit code 1 — not a silent partial
start.

## Phase: database layer — models, first migration, resumed session

**Asked for:** this phase spanned two sessions. An earlier, restarted
session had already produced `app/id.py` (a hand-rolled UUIDv7 generator,
since this repo pins Python 3.11 and `uuid.uuid7()` doesn't land until
3.14), `app/db/base.py`, `app/db/models.py` (SQLAlchemy models for `users`,
`circles`, `memberships`, `conversations`, `messages` matching
`docs/SCHEMA_DRAFT.md`), and `tests/test_models.py` written test-first
against that schema — but was blocked on Docker not being installed, so
none of the DB-dependent tests had ever actually run. This session's brief
was: confirm that state matches expectations before touching anything
(STEP 0), then — since Docker Desktop was now installed — start Postgres,
generate and verify the first Alembic migration, create a test database,
migrate both, run the full suite, and document the workflow in the README
(STEP 1), without committing anything.

**Produced:** STEP 0 was read-only verification — `git status`, reading
every named file in full, and running both test commands the user
specified — before any docker or alembic command ran. That confirmed the
57 pre-existing tests still passed, `test_models.py`'s one DB-independent
test (`test_uuid7_helper_is_time_ordered`) passed, and its other 7 tests
failed with `OperationalError: connection to server ... Connection
refused`, exactly the expected blocked state. Only after reporting that
back did STEP 1 begin.

**What was wrong — Docker was assumed running but wasn't, caught before
acting on the assumption:** the instructions stated Docker Desktop was
"confirmed via `docker version` showing both a Client and Server section."
Running that command first, rather than trusting the description, showed a
`Client` section only, then an error: `failed to connect to the docker API
at npipe:////./pipe/dockerDesktopLinuxEngine ... The system cannot find the
path specified`. Checking further (`Get-Process 'Docker Desktop'`,
`Get-Service com.docker.service`, a process list filtered on `docker`) found
no Docker Desktop process and no service running at all — the engine wasn't
starting slowly, it wasn't running. Rather than guessing at a fix (or
silently running `docker run` against a context that might not resolve),
this was surfaced directly and the user was asked how to proceed: start it
themselves, have it launched on their behalf, or stop the docker-dependent
work entirely. The user chose to have it launched. `Start-Process` on
`Docker Desktop.exe`, followed by polling `docker version` every 5 seconds,
got the engine responding (`Server: Docker Desktop 4.87.0`) in about 10
seconds, and STEP 1 proceeded from there as instructed — the container, the
migration, both databases, and the full suite all completed cleanly on the
first attempt.

**Also caught before calling the phase done — a stale `.env`:** `.env`'s
existing `DATABASE_URL`
(`postgresql://satsandesh:satsandesh@localhost:5432/satsandesh_dev`) was a
Week 1 placeholder — its own trailing comment said "not yet used" — and
didn't match the credentials the instructed `docker run` command actually
creates (`POSTGRES_DB=satsandesh`, the default `postgres` superuser,
password `devpass`; no `satsandesh` user or `satsandesh_dev` database exists
in that container). Left alone, `alembic revision --autogenerate` and every
later `alembic upgrade head` would have failed connecting to a database that
doesn't exist. Fixed by pointing `.env` at the container's real credentials
(`postgresql://postgres:devpass@localhost:5432/satsandesh`) before
generating the migration — `.env` is gitignored, so this didn't touch
version control — and flagged to the user in the phase report rather than
left as a silent, unexplained deviation from the literal instructions.

**Decided differently:** none on the migration content itself. Autogenerate
is documented as unreliable at capturing `CHECK` constraints on some
SQLAlchemy/Alembic version combinations, so the generated migration file was
read in full against the explicit checklist (every `CHECK`, the partial
index, the `(author_id, client_msg_id)` `UNIQUE`, every FK's `ON DELETE`
clause) before treating it as done. All of it came through correctly on the
first generation; no hand-editing was needed.

**Follow-up, same phase:** after the initial report, the user asked for
three more things before committing: sync `.env.example`'s `DATABASE_URL`
to the same real credentials (so the next person copying it doesn't hit the
same connection-refused confusion), fix the two README lines flagged as
stale in that report ("Out of scope this week: ... a database", and "12
tests across 4 files" — now 65 across 12), and this journal entry. All
three were diffed for the user before being asked to commit; nothing in
this phase was committed by the assistant at any point, per standing
instruction.

## Known issue, flagged Week 3 Phase 7 — real boot can't resolve `contracts/`, pytest can

Recreating `.venv` from scratch (required to get real pinned versions for
`pywebpush` into `requirements.txt`, per the documented regenerate process)
surfaced a **pre-existing** gap, not something this phase's changes caused:
`python -m uvicorn app.main:app` fails with `ModuleNotFoundError: No module
named 'contracts'`, since `contracts/` lives at the repo root, outside
`services/gateway/`, and nothing in this package's config makes it
importable for a direct interpreter/uvicorn invocation. `pytest` itself is
unaffected — confirmed all 118 tests still pass, and empirically confirmed
the repo root lands on `sys.path` during a pytest run by other means pytest
doesn't fully explain in the time spent on it, so it wasn't chased further.
`alembic` is also unaffected (`alembic/env.py` only imports
`app.config`/`app.db.base`/`app.db.models`, none of which touch
`contracts`). Confirmed with the user this is a real, separate fix — not
folded into push-notification logic — to be done as its own small step
right before Phase 7's real-browser verification, since that step needs an
actual running server, not just pytest.

**Resolved, Step 3 (real-browser verification prep):** `PYTHONPATH=../..`
on the direct `uvicorn` invocation, documented in README.md's Quickstart —
not a new packaging scheme (turning `contracts/` into an installable
package) and not a `sys.path` hack living in application code. Chosen
specifically because `services/ai/README.md` already documents this exact
convention (`PYTHONPATH=../.. ./.venv/Scripts/python.exe
tools/generate_fixtures.py`) for the identical problem — this service's
`app/ws.py`/`app/messages.py`/`app/push.py` importing `contracts/` outside
of pytest, which has its own `conftest.py`-based `sys.path` insertion that
only ever applies to test runs. Matching the sibling service's established
answer beats inventing a second way to solve the same problem. Tradeoff:
this has to be remembered on every direct interpreter/uvicorn invocation
(easy to forget, would surface immediately as `ModuleNotFoundError:
No module named 'contracts'` if it is) — a real packaging fix (installing
`contracts/` as an editable dependency) would make it automatic, but that's
a bigger, cross-cutting change touching `services/ai/` too, out of scope
for this one-service fix.

Verified directly, not assumed: booted `python -m uvicorn app.main:app`
for real from `services/gateway/` with `PYTHONPATH=../..` set (PowerShell,
`Start-Process` with `-PassThru` so the returned PID is the real Windows
PID directly — no Bash-job-vs-OS-PID mismatch risk this time, per Finding 2
above). `GET /health` returned `{"status":"ok"}` and `GET /health/ready`
returned `{"status":"ok","checks":{"postgres":"ok"}}` — the latter proves
every router (including the ones that import `contracts/` at module level:
`app/ws.py`, `app/messages.py`, `app/push.py`) loaded cleanly, not just
`/health`'s own dependency-free path. Process stopped via `Stop-Process`
on that same confirmed PID; a follow-up `Get-NetTCPConnection -LocalPort
8000` came back empty, confirming port 8000 was actually released rather
than trusting the stop command's own exit code.

## Phase: job queue, retention sweeper, end-to-end proof (Week 6, continued)

**Asked for:** a durable job queue (tests first, prove a queued job
survives a killed-and-restarted process — "notes survive a saturated
CPU"), then, in a later prompt: an audio retention sweeper enforcing a
real 30-day window (row and bytes both actually deleted, tested with an
artificially aged artifact), a real end-to-end proof of a media upload
flowing through the queue to `services/ai/mock/` (never real ASR), the
Month-1 exit-gate smoke path (1:1 message, circle post, announcement)
re-run against this week's schema changes, and honest documentation of
what was guessed.

**Produced:** `app/db/models.py::Job`, `app/db/repository.py`'s
`enqueue_job`/`claim_next_job`/`complete_job`/`fail_job`/
`compute_backoff_seconds`, `app/jobs.py`'s worker loop, wired into a new
`app/main.py` lifespan (this app had none before). Then
`app/retention.py`'s sweep, on its own timer in the same lifespan. Then
`app/jobs.py::_handle_transcribe_media`, enqueued from
`app/media.py::upload_media` for every genuinely new upload. Tests first
throughout — confirmed failing for the right reason (`ImportError`, not
some unrelated error) before any implementation existed, at the specific
commit before implementation landed.

**What was wrong:**

- **SSH access broke mid-task, and the fix surfaced two independent
  wrong assumptions, not one.** Access to the shared server
  (10.110.11.31) stopped working outright (`Permission denied
  (publickey,password)`) partway through Step 2 of the job-queue work.
  The user provided the real login (username `satsandesh`, not
  `veerendra` — a wrong assumption carried from earlier in this
  engagement without ever being checked against the one place it was
  actually written down, `infra/deploy/sync-all.sh`, which had the
  correct username the whole time). Fixing the username alone wasn't
  enough: the first real test run then failed with `role "postgres"
  does not exist` — the actual Postgres superuser is `satsandesh`
  (`.env`'s `POSTGRES_USER`), not the placeholder `postgres` used in
  every earlier session's throwaway-DB script. Both were caught by
  reading the actual `.env`/script content directly rather than
  continuing to assume, per HONESTY — not by guessing again.
- **Direct uvicorn boot hit the exact `contracts/` import gap this
  journal already documented once, for the CI-job phase and pytest.**
  Standing up a real containerized gateway (not through pytest, for the
  Step 3 kill-and-restart proof and the Step 2 live proof) crashed with
  `ModuleNotFoundError: No module named 'contracts'` — the same root
  cause as the "Known issue, flagged Week 3 Phase 7" entry above
  (`services/gateway/conftest.py`'s `sys.path` trick is pytest-only, and
  does nothing for a real `uvicorn` process), just rediscovered the hard
  way instead of remembered. Fixed the same way that entry already
  settled on: `PYTHONPATH` set to the repo root on the container
  invocation, not a code change.
- **A retention test failed on `ObjectDeletedError`, and the bug was in
  the test, not `app/retention.py`.** `tests/conftest.py`'s `db_session`
  fixture expires ORM objects on commit by default. Three of six new
  retention tests accessed `.id` on an already-swept `MediaObject`
  instance *after* the sweep (which runs in, and commits via, an
  entirely separate `Session`) had already deleted that row for real —
  triggering a lazy reload against a row that no longer existed, instead
  of the assertion actually running. Confirmed on the server (all three
  failed with the same traceback), fixed by capturing each id into a
  plain variable immediately after creation, before any commit — not by
  changing `app/retention.py`, which was correct throughout.
- **`ruff check`/`ruff format` were not installed locally** for most of
  this session, so every formatting nit round-tripped through a full
  server test run to discover. Installed `ruff` locally
  (`pip install ruff`, invoked as `python -m ruff` since the console
  script wasn't on `PATH`) partway through, which cut the
  fix-commit-rerun cycle from several minutes to a few seconds per
  issue — should have been done at the very start of the job-queue work,
  not partway through the retention work.
- **`test_config.py::test_settings_load_from_env` fails on every server
  run, unrelated to any of this week's code.** `docker compose run`
  inherits `docker-compose.yml`'s own `environment:` block for the
  `gateway` service, which sets `CORS_ORIGINS` from the server's real
  `ALLOWED_ORIGINS` (`.env`) — so the test's expectation of an empty
  default never holds under this specific test-invocation method, even
  though it holds fine under the real CI (`.github/workflows/ci.yml`,
  which runs bare `pytest` with no `docker-compose.yml` involved at
  all). Confirmed by running the identical test against `team/main`
  through the identical harness before concluding this wasn't a
  regression — it fails there too, for the same reason.

**Decided differently:** the job-queue and retention work continued on
the same branch (`feat/m2-week6-job-queue`) rather than starting a new
`feat/m2-week6-<thing>` branch per DISCIPLINE's usual one-branch-per-
phase rule. Reason: the retention sweeper's `transcribe_media` handler
needs `app/jobs.py`, which only exists on this branch — team/main won't
have it until the job-queue PR (#71) merges. Stacking a second branch on
an unmerged one is exactly the setup that caused this week's earlier,
separate incident (PR #63's code silently stranding on an orphaned
branch when its base PR merged and GitHub didn't retarget it) — avoiding
a second stacked branch and continuing linearly on the one already-open
PR was judged the safer of two imperfect options, not a default the
DISCIPLINE instruction actually anticipated. Flagged here rather than
silently deviating from the stated rule.

## Phase: Week 6 hardening -- "notes survive", checked against the deliverable

**Asked for:** complete Week 6 fully, without flaws. Re-read the merged
work against its own deliverable ("notes survive a saturated CPU") rather
than against the PRs that built it.

**Produced:** failing tests first (confirmed red on the server for the
right reasons), then fixes: WebSocket `message.send` validates `media_ref`
(PR #73 only closed the HTTP path); the job queue gained lease ownership
checks, a lease heartbeat, per-process unique worker ids, permanent-failure
handling and a `JOB_MAX_ATTEMPTS` that is actually read; `GET /media/{id}`
is now authorized; messages left `pending` by a restart are re-scheduled at
startup; the proof-only transcription job is opt-in.

**What was wrong -- including in my own earlier work:**

- Real flaws found only by re-reading, not by any failing test: any
  logged-in user could download any voice note; `JOB_MAX_ATTEMPTS` was
  documented and ignored; a worker whose lease expired could overwrite the
  job's new owner; a restart left `pending` messages undelivered forever.
- **My first "saturated CPU" proofs were not saturated.** I ran the gateway
  with `docker run --cpus=1` plus four busy loops and reported it as pinned
  to one CPU. A check I added only because upload latency (31 ms) looked too
  healthy showed `cfs_quota_us = -1` -- the limit was never enforced on that
  host -- and `--cpuset-cpus` was ignored the same way (`Cpus_allowed_list`
  stayed `0-15`). Four loops on 16 cores saturate nothing. Two earlier runs
  and their "passes" proved the kill/restart path but not CPU saturation.
  The final runs pin the gateway, the load driver and the busy loops to one
  core with `sched_setaffinity`, verified from `/proc`; only there did
  latency move (p50 27 -> 107 ms, worst 80 -> 576 ms, same core, same notes).
- Two mutation checks were first reported "passing" when the mutation had
  silently failed to apply (a quoting error in my own helper). Caught
  because the result matched the unmutated run; redone, and both tests then
  failed as they should.
- Two of my own scripts used `ps` (absent in the image) and a `GROUP BY`
  over an aggregate, printing empty evidence rather than failing. Treated
  empty evidence as no evidence.

**Decided differently:** `TRANSCRIBE_ON_UPLOAD_ENABLED` defaults off. The
earlier Step 2 proof asked for the flow end to end against the mock; that
still works when switched on, but on by default it creates a job that
cannot succeed on staging (ai-services is a health-check stub) for every
upload, and every real browser note (`webm_opus`) has no AI-contract format.
`app/undo.py` was deliberately not rewritten: restart recovery is additive;
moving the undo window onto the jobs table is the proper fix and would
rewrite another member's module.

## Week 7 Phase 2 -- the AI-service client (`feat/m2-week7-ai-client`)

Built from reading `services/ai/*/app.py`, not from the contracts alone.
What reading them changed:

- **The Week 6 transcribe handler could never have worked against the real
  ASR.** It sent `media:<uuid>`; the real services open `uri` as a local path
  and would answer 422 for every note (which my own 4xx-is-permanent rule
  would then have dead-lettered on the first try). The mock never opens the
  file, so nothing I ran in Week 6 could have shown it. `app/ai_audio.py` +
  `AI_AUDIO_MOUNT_ROOT`; the choice of shared volume vs. a contract change is
  left to M3 (OPEN_QUESTIONS #11).
- The services fail in five different shapes (503 PipelineError, 422
  PipelineError, FastAPI's default 422, bare 500, `degraded` on a 200) and
  the mock fails in a sixth (every code as 422). `app/ai_client.py` collapses
  them into "retry or give up", deliberately returning (not raising) a
  degraded 200 -- moderation's fail-closed HOLD is a decision, not an outage.
- The demo console, which the brief called the reference, never reads
  `degraded` and does its chaining in the browser; it was only a reference for
  timeouts.

Checking: the first sabotage of "a degraded 200 must not raise" was reported
CAUGHT -- by the wrong test (my mutation made `.json()` blow up on an
unrelated case first, and `-x` stopped there). Redone with a mutation that
cannot reach other paths and without `-x`: the two intended tests fail. A
sabotage that "passes" is only evidence if the right test is the one that
failed.

Process: I committed the implementation as a "wip" checkpoint to push it to
the server for its DB-backed tests (the local Python lacks
`pydantic_settings`). The message is poor; history is not rewritten.

## Week 7 Phase 3 -- the moderation trail (`feat/m2-week7-moderation-store`)

- Append-only is enforced by a trigger, so the shared test teardown (which
  `DELETE`s every table) would have broken the first time an event existed;
  that forced the explicit, transaction-local purge opt-in and a one-line
  change to `tests/conftest.py`. The opt-in is itself tested, including that
  it never allows an `UPDATE`.
- **My first mutation run for this phase was invalid and I threw it out.**
  The DB-level sabotages (drop a trigger / a CHECK) were "restored" with
  `alembic downgrade -1 && upgrade head`. After the first one, the downgrade
  failed on the already-dropped trigger, rolled back, and left the database
  mutated -- so every later "CAUGHT" included earlier sabotage (failure counts
  grew 6, 7, 9, 11, ...; the final "unmutated" run had 17 failures). The signal
  was the final unmutated run not being green; I only trusted it because I
  printed it. Redone with a restore that drops everything the migration made,
  re-stamps and re-applies it, and a hard precondition that the unmutated
  suite is green before each mutation: 15 mutations, each now fails only the
  tests that guard it (1-3 tests each), final run green.
- The migration was also checked both ways on a throwaway database: single
  head before and after, `downgrade -1` removes the table and the trigger
  function, `upgrade head` brings them back.

## Week 7 Phase 4 -- storing and serving the pipeline's output (`feat/m2-week7-renderings-store`)

- "Fixed at delivery" (M1's answer on #83) is enforced inside each write's SQL
  (`INSERT ... SELECT ... WHERE EXISTS (pending message)`, conditional
  `UPDATE`), not a check followed by a write: `fan_out_message` flips
  `pending` -> `sent` concurrently, and a check-then-write could slip a
  rendering in after delivery. Two Postgres traps on the way: an
  `INSERT ... SELECT` of a bare NULL is typed `text` and refused by a uuid
  column (every value is cast), and `SET LOCAL`-style purge from Phase 3 is
  untouched.
- Found while reading `fan_out_message` (for the wire mapping): it flips
  `pending` -> `sent` after the undo window and does not look at the
  pipeline at all. If the pipeline takes longer than the window (CPU ASR/MT/TTS
  on a shared server very plausibly does), the message is delivered with no
  renderings, and -- because writes now stop at delivery -- they can never
  arrive. The orchestrator (Phase 5) must gate delivery on the pipeline, not
  just add a stage; that is its design note's first question.
- A page of messages costs one renderings query (plus one for any audio), not
  one per message -- tested by counting statements.
- Sabotage check, done the way Phase 3's should have been (rebuild from a known
  migration between mutations, hard "unmutated is green" precondition): 25
  mutations. **One survived**: removing the visibility filter inside
  `renderings_for_wire`, because `message_to_out` filters the same thing again,
  so nothing leaked either way. That is a real gap (the helper's own promise and
  its query cost were untested), so I added a direct test and re-ran: caught.
  A surviving mutant that is "equivalent at the output" is still a finding.

## Week 7 Phase 5 -- the orchestrator (`feat/m2-week7-orchestrator`)

- The design note came first because the obvious build -- "add a `process_message`
  job" -- is wrong: `fan_out_message` flips `pending -> sent` at the end of the
  undo window without looking at the pipeline, so any pipeline longer than 30s
  delivers a message with no renderings (and Phase 4's fixed-at-delivery rule
  then forbids them ever arriving). The gate (`messages.pipeline_state`, set in
  the same transaction as the job) and the ordering argument (commit `complete`,
  then read the clock) are what the phase is really about; the tests for it
  include one that reads the state from a SECOND connection at the moment
  delivery is requested.
- Planning the sabotage check found two behaviours my tests did not pin: a run
  resumed after a verdict must not ask for a second one, and the author's own
  language must not be rendered for a circle of others. Tests added before
  running anything, because those mutations would have survived.
- My first heredoc-driven patch script was rejected by the shell at parse time
  and applied nothing; I checked `git status` and a grep before assuming it had,
  then re-did it from a file. (Same near-miss class as the broken restore in
  Phase 3: confirm the thing happened.)

## Week 7 Phase 6 -- the moderator console routes (`feat/m2-week7-moderation-api`)

- Checked the role against the DATABASE, not the token: reading `app/auth.py`
  showed the stub derives `role='elder'` for every token, so the repo's own
  `require_role("moderator")` could never pass on this gateway. (And that the
  whole moderation surface then rests on an unauthenticated identity -- #23.)
- All the new tests passed on the first run, which proves little. Planning the
  sabotage check showed that my "second release is a 409" test never reaches the
  atomic claim: the status pre-check refuses first, so the conditional UPDATE
  that actually makes two simultaneous moderators safe was untested. Wrote a
  real race (the other moderator's decision lands between the route's read and
  its claim) and re-ran. Also: my first draft of that mutation ("`if False and
  not ...`") would never have called the claim at all and so would have been
  "caught" by every test for the wrong reason; replaced with one that keeps the
  call and ignores its result.
- A confused test of mine (it tried to write a rendering onto an already-held
  message, which is correctly refused, then asserted something meaningless) was
  rewritten rather than left passing.

## Week 7 follow-up -- the read path leaked unpublished messages (`fix/m2-sync-hides-unpublished-messages`)

- Found while designing the end-to-end proof for Phase 7: I planned to poll the
  recipient's sync and assert "nothing appears until the pipeline finishes",
  and stopped to check what `get_messages_since` actually filters. Nothing.
  Confirmed with failing tests before touching code (19 failing, 10 passing).
- **What I had claimed and how it was wrong.** Phases 4-6 said a held or
  pending message was "hidden until out". That was true of renderings and the
  transcript (and of the fan-out), and false of the message itself: its text
  and audio reference were readable by the recipient through a plain sync.
  My tests read the held message as the AUTHOR, which is the one view that was
  always allowed. A test that only exercises the permitted viewer proves nothing
  about the forbidden one.
- Six existing tests (other members') only passed because of the leak: they
  posted a message and read it back as the recipient inside the undo window.
  Each now delivers it first and keeps its intent; recorded in the PR so a
  reviewer can see them as part of the fix rather than as noise.
- My new paging test failed on the fixed code and for a moment looked like a bug
  in the fix; it was the wrong query-parameter name (`since` vs the route's
  `since_id`), which in turn exposed the README/gateway mismatch (OPEN_QUESTIONS #25).

## Week 7 Phase 7 -- the AI services in compose, and a proof (`feat/m2-week7-compose-ai`)

- **My first proof run was worthless and I nearly reported it.** It used a 2 s undo
  window, and the CPU pipeline finished inside it, so "the recipient saw nothing until
  the pipeline finished" was true for a reason that had nothing to do with the delivery
  gate. Caught by looking at the timings (visible after ~1 s) instead of the "pass".
  Re-run with `UNDO_WINDOW_SECONDS=0`, which makes delivery fire before the pipeline
  can have finished: now the result can only be the gate.
- **My tooling destroyed its own evidence.** `tee /dev/stderr` re-opens the log file
  (stderr was redirected into it) with truncation, wiping the output of the first two
  scenarios and leaving NUL bytes. Noticed because a `grep` said "Binary file matches".
  The scenarios were re-run, not reconstructed from memory.
- The same log exposed a setup bug (every moderation call was 403): the stub auth only
  flushes a new user row, and a request that ends in 403 rolls it back, so "provision
  by first request, then UPDATE the role" updated zero rows. Users are now inserted
  directly.
- **Two things I expected to work did not, and both are real findings, not test bugs:**
  the real ASR transcribed a sine tone as "Beep" and digital silence as "You" (so the
  "no speech -> hold" path never fires; OPEN_QUESTIONS #26), and a released
  pipeline-failure hold carries no renderings (#27). I rewrote the scenario around
  what the system actually does instead of re-tuning the input until it "held".
- Found along the way, fixed separately (#93): the sync read path leaked messages that
  were not out.

## Week 7 -- `GET/PATCH /me/settings` (`feat/m2-me-settings`)

- The client already existed, so the first job was reading what it sends (all four fields on
  every PATCH, times as "HH:MM:SS", explicit null to clear) rather than designing a shape.
  Its comments named files that do not exist (`contracts/chat/users.py::QuietHoursUpdate`,
  `app/users.py`) -- written expecting me to build them.
- Reading the quiet-hours consumer showed the feature would have shipped working and doing
  nothing: no timezone -> never suppressed, and the client sends no timezone. Recorded (#28)
  and written down as a test that documents the trap instead of hiding it.
- A first-time user's row is only flushed by the stub auth, so a PATCH that does not commit
  loses it. Tested by rolling the session back and checking the row survived -- a test that
  reads back through the same session would have passed either way.
- Routing: `handle /me` in the Caddyfile is an exact match, so `/me/settings` would have
  reached the elder-app. Instead of trusting `caddy validate` ("Valid configuration" only
  means it parses) I ran the real Caddy against three fake upstreams, before and after. That
  also showed `/audio-labels/send` had been reaching the elder-app since Week 5 -- M1's
  hold-to-hear buttons have never worked behind Caddy. Fixed in its own commit.
  `/moderation*` was checked to still NOT reach the gateway.
- One surviving mutant ("contract_version is patchable"): equivalent -- setting a stray
  attribute on the ORM object has no effect anyone can observe -- so no test was invented for it.

## Week 7 -- a completeness check found a stage I had silently skipped

- Asked "is M2's Week 7 done?", I answered from my own phase list instead of the plan's
  task line. Checking it against `docs/retro/month-1.md` showed the task is "denoise ->
  transcribe -> pivot -> moderate -> render", and I had built everything but denoise. No
  contract or service for it exists, so the omission was understandable -- but I never wrote
  it down, and my earlier statement that the code in my lane was done after the merges was
  therefore wrong: it was done except for a stage I had not mentioned.
- Recorded as OPEN_QUESTIONS #30 and asked of M3 on #98 rather than invented: the contract and
  service are M3's, and I have no evidence denoising helps.
- When this was written the real MT and render services had never run (no `HF_TOKEN`), so
  "a note becomes N renderings" had only been shown against the mock. **Since then they
  have run, end to end (#102, 2026-10-04):** MT and render work and a note became the
  right renderings for its readers. The weak link turned out to be the real ASR on Telugu
  (wrong script, wrong meaning, erratic latency), which is M3's and is recorded on #98.

## Week 9 -- a test that introspected the wrong thing almost passed while checking nothing

- The satsang contract's mock test enumerated routes from `app.routes` to prove no GET returns
  the stream key. In FastAPI 0.143 `include_router` appends one opaque `_IncludedRouter` object
  instead of flattening child routes, so **every router-mounted path is invisible there**: the
  filter found zero paths. It failed only because I had asserted the list was non-empty first.
  Without that one guard it would have iterated nothing and reported green. Rewritten to
  enumerate `app.openapi()["paths"]`, which does see all six, with the guard kept.
- The lesson is the guard, not the framework: a test that searches for something bad must first
  prove it is searching somewhere.
- A database that holds a status and its timestamps CONSISTENT does not forbid an illegal MOVE:
  `ended -> live` is one UPDATE (clear `ended_at`) and every CHECK still passes. I had called the
  Phase 1 table finished; the Phase 2 transition tests showed nine illegal moves going straight
  through, and a trigger was needed. The tests rewrite the timestamps to match each new status, so
  only the transition rule can object.
- Phase 3, the real media server: the first recreate-the-gateway test printed "address changed: NO" and so proved nothing; a second run parked a container on the old address, and a control with the hostname resolved once at start got the 502 that the resolver prevents. The same run showed a refused duplicate publish ending a live satsang, which no mock could have shown.
- Phase 4, the admin page: 92 green tests did not mean the date guard was tested; a sabotage run left it standing because the inputs I tried ("next thursday") were refused by a different check, and it fell only to dates a browser parses leniently ("2026-10-14"). The page keeps the token and the stream key out of Reflex state entirely, so what the tests prove about them is that Python never receives them.
- Week 10, the listener's screen: the state of a Reflex page survives a reload, so the second satsang an elder opened briefly carried the first one's stream address, and a removed `<audio>` element keeps playing with no button to stop it; both only showed in a browser (not in 100 green unit tests), and are now tests too. Sabotage found five untested guards and the fix for each was a test, not a comment.
- Week 10, the cut-off end (OPEN_QUESTIONS #52): the screen now asks the player to finish() instead of stopping it. A fake audio element could not show that hls.js keeps playing once the playlist is gone, so headless Chrome played AAC segments from a server that then deleted them: 9 s heard after the end was noticed, 0 before. Not a phone, not nginx-rtmp.
- Week 10, the gate: I walked the done-when clause against staging first and it failed on every part, because the green tests and the throwaway stacks all stood in for the phone and the person; so the verdict is FAIL with what would turn each around, the latency number is written as a prediction that has never been measured, and the open questions went into one ledger entry because six unmerged PRs already rewrite the entries they would have edited.
- Week 10, the deploy planned, not run: the state I expected of staging was wrong in three ways that each would have hurt (its database is at `a7c2e91f4b36`, not an older revision; the running Caddy holds no route past `/onboarding*`; and its Caddyfile mount is a stale copy, so `restart` would reload the OLD routes and only `--force-recreate` works), and the one I had not thought to test, that staging's current gateway image crash-loops on the new revision, decides the rollback order. Each is in `infra/satsang/DEPLOY.md` with how it was seen.
- Week 10, the reminder clock: the brief and `register_handler`'s own docstring both said `transcribe_media` is wired through it in `app/main.py`, and reading the code showed `register_handler` is called nowhere (both real handlers sit in the static `_HANDLERS` dict) and that registering inside the lifespan would crash every second `TestClient`, so the one line went at module level; a sabotage run then found the row lock had no test, so a two-thread test was written for it.
- Week 10, the reminder delivered: 63 green tests against the scripted fake did not say the real render service has no English voice (it answers `text_only`); only running it for real did, so that is now a test and a docstring line. The handler also commits mid-way on purpose (a transaction idle across the render call would be killed at 30 s), which the pipeline's `_ai()` helper could not be reused for because it would have released the row lock.
- Week 10 follow-up, one satsang by id (contract): the brief asked for a version bump, but common.py's own rule bumps only when a payload field changes, and a bump here meant re-stamping 39 files including another member's; the user chose no bump, so the new 'ended' golden fixture is what pins the shape.
- Week 10, phase 4, the admin page and CI (#47): the brief hoped for a speaker list "without exposing more than names", and the gateway already had `GET /admin/users`, but for administrators only and with roles and dates besides the names, so I used it from the browser script (names and ids kept in the page's own `<select>`, a count handed to Python) and left a moderator on the typed id rather than add a route that would give every member's id to a moderator. The words went into one file in three languages with tests for matching keys and placeholders, and I said in the file and the open question that no native reader has read them. Opening the page in a real browser against a stand-in gateway found a bug the Node fake-DOM tests could not: the hidden "Hide" label stayed invisible after Show, because the page hides it with a CSS class and my script cleared an inline style that does not override the class; I fixed it and changed the tests after seeing it, not before. The new CI job fails if any test is skipped, because a missing Node or jsdom would otherwise be a green run that tested nothing.
- Week 11 phase 7, the questions table: the brief said table `questions`, my own D4 had said `satsang_questions`, so the brief's name won (and `question_events` for the trail); the first green run of 61 store tests looked too smooth, and three sabotages (the legal-moves trigger, the one-open index, the `queued_at` rule on the speaker's list) each turned it red; the sabotage runs also exposed a flaky "latest event" test, because two events written in one transaction share `created_at` and a UUIDv7 is not ordered inside a millisecond, so the trail got an identity `seq`; my first round-trip printout queried the wrong database and showed empty catalogs, which is not a proof, and was redone with `-d`.
- Week 10, phase 3, the push key (contract): a page cannot subscribe for push without the server's VAPID public key and no route gave it (only a settings value and a manual-verification page where a human pastes it), so this adds `GET /push/vapid-public-key` to the contract and the mock, public because the key is public. The shape is pinned as a real 65-byte P-256 point, and the mock's key is a real point too, because a made-up 87 characters would pass a pattern and then fail the browser's own `subscribe`. I did not bump `CONTRACTS_VERSION`: it is a new payload on a new route and the history bumps for those, but a bump re-stamps every fixture and collides with #186's 0.12.0, so I left it for the user to decide and said so in the PR; the fixture is stamped with the current version.
- Week 11, the question feature design (phase 5): the brief said the plan's feature text was in it and it was not, so I designed from the brief and said so; the checks that changed the answers were reading `moderation_events` (its `message_id` is NOT NULL, so a question needs its own table), `jobs.py` (dead-letter hooks are private, so a dead question job needs a sweep or an additive hook) and the measured 74-120 s Telugu pipeline (so "several seconds" is wrong and ordering by finish time starves Telugu); one claim I wrote from memory (listener screens poll) was false on main and I removed it.
- Week 11, the question contract (phase 6): the brief listed one status type and one asker view, and writing the speaker's shape showed D1 had a hole -- a question still `received` when the satsang ends becomes `unanswered`, and a speaker's list that shows `unanswered` would then show a question nobody had ruled on; so the mock records `queued_at` and the speaker sees an unanswered one only if it had been queued (the real table needs the same column); three status types instead of one (stored, speaker's, asker's) so held and blocked cannot reach the speaker by type and read as one word to the asker; the bump is 0.15.0 because M1's #186, #190 and #205 hold 0.12.0 to 0.14.0 unmerged (I first took 0.14.0 and found #205 had taken it too while reviewing open PRs).
- Week 11 phase 7, the question API: it imports the message pipeline's helpers instead of extracting them (D2's plan), so `pipeline.py` and its tests are byte-identical to main (102 pipeline tests before and after); sabotage found two holes the green run hid, the stream-end hook's question sweep had no test and the first real-process kill test passed even with the pivot redone, because it never looked at what the killed child had called (each child now logs its stage calls); the brief said an AI outage "holds" a question but D1 and the merged contract say `failed` (never shown either way), and the brief's `/answered` and idempotent "done" changed the #206 mock, not the other way round.
- Week 11 phase 8, the gate: recorded as FAIL, not "pass with a qualifier", because every translation and verdict on the local stack was a fixed string; the run still found two things the 400-odd unit tests had not (no feedback for a second after a press, a sentence said twice), and Docker Desktop not starting here is why there was no media server or real model.
- Week 10, the reminder's lock and the stream's login: measuring before deciding overturned my own question. #49 said sending outside the lock would trade at-most-once for at-least-once, but the code was already at-least-once with the whole audience as the duplicate; and the hang that mattered was not slowness but a push call with no timeout, which wedged the worker for good (a green suite of 1320 tests had never run one). #40 turned out to be a question the code had already answered (no circle anywhere), so the work was a tripwire test and a costed record.


- Week 10, phase 3, push to a phone: the unit tests were green while every push carried a time-to-live of 0, which drops it for any phone not reachable that instant; trying a real browser is what made me look. That browser never received a push (its connection to Google sat in backoff), so the gate's second clause stays FAIL.

- Week 11 phase 8, the screens: the design (D8) said the speaker's page polls `?since=<ticket>`, and writing the test showed that cursor skips a spoken question which clears after a typed one asked later, so the page reads the whole queue; the recorder is its own asset and never touches the satsang's `<audio>`, and seven deliberate breakages each failed a test.
- Week 11, review of the screens (#209, M4): the queue page signed itself out on a 401 but left the refused token in sessionStorage with Sign out hidden. The request helper now removes it, only if it is still the refused one, so a late reply cannot undo a newer sign-in.
- Week 14, push to a phone: the first end-to-end run said PASSED for a notification that arrived 59 s before this satsang's reminder was due; it came from the satsang an earlier failed attempt had left behind. The run now clears old satsangs and subscriptions and accepts only a notification addressed to its own satsang: accepted by the push service 1.0 s after due, shown by the worker at 1.3 s (headless Chrome, not a phone).
- Week 14, review of the reminder send (#177 and #212, M1): a push that raised kept its two-minute claim while all the job's retries came within 75 s, so that person was never reminded. The old test passed because it waited out the lease before retrying; the new one retries on the worker's real backoff. The claim is now given back, unless the push left and only recording it failed.
- Week 14, reminder retries (follow-up to #289): the fix for a push that raises left the ordinary failure untouched, a push service answering 429 or 5xx, which `send_push` reports and the job ignored, marking the person sent. The ledger now keeps the turned-away devices, so the job's retries send to those only.
- Week 10 push, review of #289 (M1): a second person signing in on a phone left its push subscription with the first, whose notifications kept arriving there; the upsert now moves the owner too. Also: subscribe takes only a public https address, the satsang list stops asking for the reminder's state once it is settled, and an unreachable line is gone.
- Week 10, the listener's screen: the state of a Reflex page survives a reload, so the second satsang an elder opened briefly carried the first one's stream address, and a removed `<audio>` element keeps playing with no button to stop it; both only showed in a browser (not in 100 green unit tests), and are now tests too. Sabotage found five untested guards and the fix for each was a test, not a comment.
- Week 10, the rehearsal prepared, not run: the checks I could make found three things a green test run had hidden. No client can subscribe to the reminder's push and `/push*` is unrouted, so it reaches no phone; the screen stops the player when the list says ended, 10 s or more before the last words arrive; and a stream with video is a different shape from the audio-only one tested. Predictions are written before the run, in `infra/satsang/REHEARSAL.md`.
- Week 10, the speaker who drops: the honest answer to "how bad" was "the satsang is over and cannot be restarted", and a stand-in test showed a pause shorter than 30 s is survived while 40 s is not, so the real question (does a phone's socket survive a Wi-Fi drop) is the rehearsal's, not a design's; the grace period was priced, deferred with a date and a reason, and the manual way out written where the demo runner will look.
- Week 11 phase 8, the screens: the design (D8) said the speaker's page polls `?since=<ticket>`, and writing the test showed that cursor skips a spoken question which clears after a typed one asked later, so the page reads the whole queue; the recorder is its own asset and never touches the satsang's `<audio>`, and seven deliberate breakages each failed a test.
- Week 11, review of the screens (#209, M4): the queue page signed itself out on a 401 but left the refused token in sessionStorage with Sign out hidden. The request helper now removes it, only if it is still the refused one, so a late reply cannot undo a newer sign-in.
- Week 11 gate with real models: I told the user the render service was not needed for an English-speaking speaker and did not start it; the first question failed, because `en` is a supported language and the job renders it (text unchanged). Found by reading the database record, not by the run succeeding.
- Week 12, backups and the restore drill: I wrote the scripts and the drill together and the drill failed twice before it passed, for reasons that were mine, not the backup's: the throwaway container had no POSTGRES_USER so my `printenv` stopped the script with no message, and then I checked out the fix with the wrong git reference and re-ran the OLD script, so the second 'failure' proved nothing. What made the third run worth believing is that it also tries three bad restores (a damaged file, a wrong passphrase, an existing database) and checks WHY each was refused. It was a restore on the same host into a fresh container, not onto a clean machine, and the record says so.
- Week 12, review of the backups (#277, M1): backup.sh counted rows and digested the media after pg_dump and tar had finished, so anything written meanwhile made a good backup read RESTORE FAILED. The drill had passed because nothing was writing. Rows are now counted in the snapshot pg_dump reads and the media digest comes from the archive; the same drill with writers running failed before and passes after.
- Week 13, the family contract: the design said a person "in at least one circle" may set an elder up, and the code showed that excludes nobody (any signed-in person can create or join any circle, and circle invites exist only as a mock), so the rule became the account's own role (moderator or admin) and the "shares a group circle" privacy rule is recorded as not yet a barrier (OPEN_QUESTIONS 57, 59).
- Week 13, the family store: the first test that a photo is refused "before its pixels are decoded" passed even with the size check deleted, because the spy that was meant to fail on decoding raised an error that `process()` itself turns into a 422; the spy now records and the test asserts nothing was decoded, and both size tests fail when the check is removed. Also: a renewal must be one UPDATE, not `issue_claim`, which would bring back a claim for someone who has already used theirs.
- Week 13, the family routes: the brief and the contract I had already shipped disagreed in three places (an unknown circle 404 vs 403, a bad photo key 403 vs 404, a 10 MB vs 2 MB upload cap), found only by writing the routes; the contract and mock were corrected in their own commit. The Caddy check was shown to fail with the new handles removed (the gateway's routes then answer from the elder app), which is the `handle /me` exact-match trap again.
- Week 13, the family screens: 37 passing jsdom tests did not show that the app's own floating microphone button covers the bottom-left of every phone screen, so the "Skip" button of the photo step was half hidden; only the headless-Chrome walk-through at 390 x 844 showed it (fixed with bottom padding, and a check that the last button scrolls clear). Writing the screens also showed the API refused every moderator who signs in the elder app's way (a raw id), which no test with a signed token could.
- Week 13, review of the family store (#286, M1): `renew_claim` replaced whatever unused claim the elder had, so after an admin re-issued a code (a new phone) the person who set the elder up could replace it and sign in as them; it now replaces only the claim the setup made (same `created_at`). The store's tests had covered a used and an expired claim, never somebody else's.
- Week 13, review of the family routes (#287, M1): a demoted moderator could still renew an unused code; photo decoding ran on the event loop; a key with thousands of digits was a 500 from int(); and a test compared two timestamps as text, so it failed on a database that is not on UTC, which ours always is.
- Week 13, review of the family screens (#288, M1): a `GET /circles` that failed was shown as "you are not in any circle", because the page turned every error into an empty list; it now says the circles did not load and offers to try again.
- Week 12 design (cards): the brief expected render might be too slow and asked for a show-then-swap design; measuring (1.4 s to 8 s) showed the 15 s hold-back hides render completely, so the swap is only a fallback; and the same run exposed that the gateway stalls above 15 concurrent requests, which turned 'push or poll' into 'poll, jittered'.
- Week 12, the cards contract: I first used one field name, `translated`, for two different ideas (the listener's text is in the language they asked for; the speaker's language can be translated at all); the tests I wrote first made the clash obvious and they became `in_your_language` and `translatable`. A script I wrote to re-wrap long lines merged code lines in the mock; the linter caught it, I restored from my copy and split the lines by hand.
- Week 12, the cards store: my first refusal tests were wrong in two ways the first run showed. A `rollback()` after the first refused statement also undid the card made earlier in the same transaction, so every later check updated nothing and 'did not raise'; and one test passed because of a foreign-key error, not the rule it named. Savepoints, and naming the constraint in the match, fixed both; then sabotaging two guards confirmed each is caught by exactly the right test.
- Week 12, the cards contract: I first used one field name, `translated`, for two different ideas (the listener's text is in the language they asked for; the speaker's language can be translated at all); the tests I wrote first made the clash obvious and they became `in_your_language` and `translatable`. A script I wrote to re-wrap long lines merged code lines in the mock; the linter caught it, I restored from my copy and split the lines by hand.
- Week 12, the cards routes and job: I assumed removing the per-language commit in the render job would make a test fail and it did not, because `pipeline._ai` already commits before every AI call; the explicit commit is a second guard, not a behaviour, and the real-process kill test is what proves a finished language survives. The two tests I had assumed were about 'ended' and 'cancelled' also hit the sessions table's own rules (live cannot become cancelled), which the database was right about.
- Week 12, the cards screens: the elder screens already have a test that every button is at least 88 px tall, and it caught my first sound button at 72 px before any test of mine did. My test for an unreadable answer caught that a card that was not an object was treated as 'no card' (and would have wiped the card on screen) instead of being ignored. The test environment I used for the earlier weeks had lost files, so I made a fresh one before any of this could run. No test here can show a speaker reading a card mid-discourse, a phone starting the sound on a tap, or a Telugu reader judging the words.
- Week 12, the held-back take-down: the gate run (real models, headless Chrome) showed a gap my unit tests could not. Listeners saw no card for about 15 s between one card and the next, because I held the show back by the stream's delay but took the old card down at once; my own test was called 'a clear takes it down at once', the bug written as a requirement. Replacing and clearing now leave listeners' screens a delay later, as the show arrives; four deliberate breaks are each caught. My first reading of that run was also wrong: the driver counted an empty live region as a card, which made the take-down look broken until I read the raw observations.
- Week 12, the gate document: I wrote 'roughly 130 s after it appeared' for how long a card stayed up, then checked the driver's sequence against the raw file and it was about 120 s, which matches the lifetime; the figure in the document is the corrected one and says it is arithmetic, not a timestamp. A table cell I had written as 'about 20.7' was in the file as exactly 20.7. My local test database also turned out to have lost catalog files, and its install was missing files too, so I could not rebuild it: the contract branch's mock tests were run without a database (they need none), and the gateway suite was run on the API branch before the cluster failed.
- Week 12, review of the cards contract (#253, M1): the poster's card took times with no zone while the listener's insisted on one; all five are now zone-aware, and a mixed pair had raised a TypeError instead of a validation error.
- Week 12, the security pass (B1/B2): the checklist said 'CORS is already enforced never to be `*` in app/main.py' and the 'Postgres on loopback' item as open; I read the code instead of believing either, and found the first untrue (nothing rejects `*`) and the second still open. The one finding I would not have guessed was that uvicorn writes the WebSocket's `?token=` into its access log; I ran uvicorn to see it rather than argue from its docs, then wrote the fix test-first with a test that runs the real uvicorn. I could not check staging, the branch-protection settings (the API shows my account a 404), or anything live, and the document says so item by item; it is not a sign-off.
- Week 12, `webm_opus` to the AI services: after #248 (contract 0.2.0) the gateway sends a browser WebM/Opus note as `webm_opus` instead of refusing it, and the old `AI_ACCEPT_WEBM_AS_OGG_OPUS` label is kept only for an AI service not yet updated. I did not turn the flag off on staging (staging is M1's and its speech containers must run the 0.2.0 code first), and I changed the one test that said 'refused by default' rather than leaving it to pass for the wrong reason.
- Review of #289: merged main and moved the first push migration onto `9c4e7a1b3d52` (one head again).
- Review of #286: merged main and moved the family migration onto `9c4e7a1b3d52` (one head again; profile photos are not `media_objects`, so the purge is unaffected).
- Week 13, the gate: the first machine run's "arrow is upright" check also passed on the sideways original, so it could not fail; it was replaced and shown false on sideways pictures before it was trusted. The run also found the four PRs failing the required secret scan on made-up photo-link values that every local test had passed: open the PR's checks, not just the local ones.
- Week 14, push to a phone: the first end-to-end run said PASSED for a notification that arrived 59 s before this satsang's reminder was due; it came from the satsang an earlier failed attempt had left behind. The run now clears old satsangs and subscriptions and accepts only a notification addressed to its own satsang: accepted by the push service 1.0 s after due, shown by the worker at 1.3 s (headless Chrome, not a phone).
- Week 14, review of the reminder send (#177 and #212, M1): a push that raised kept its two-minute claim while all the job's retries came within 75 s, so that person was never reminded. The old test passed because it waited out the lease before retrying; the new one retries on the worker's real backoff. The claim is now given back, unless the push left and only recording it failed.
- Week 14, reminder retries (follow-up to #289): the fix for a push that raises left the ordinary failure untouched, a push service answering 429 or 5xx, which `send_push` reports and the job ignored, marking the person sent. The ledger now keeps the turned-away devices, so the job's retries send to those only.
- Week 10 push, review of #289 (M1): a second person signing in on a phone left its push subscription with the first, whose notifications kept arriving there; the upsert now moves the owner too. Also: subscribe takes only a public https address, the satsang list stops asking for the reminder's state once it is settled, and an unreachable line is gone.

- Week 14, the events contract: "delete drafts only" and "a cancelled event never silently vanishes" disagree once a published event can return to draft, so only a never-published draft can be deleted (OPEN_QUESTIONS 68).
- Week 14, the events store: the voice is made when an admin enters an event, which can be months before the day it is heard, so the 30-day media sweep would have deleted it; the sweep now spares the audio of an event still to come (removing that line fails two tests).
- Week 14, phase 3: the calendar's routes (`app/events.py`). Publishing waits while the voices are still being made, so none can arrive after the admin said yes; a draft's audio is deleted only if nothing else points at it, because identical audio by one admin is stored once. Unit and route tests on a real Postgres with planted audio; no model was run.
- Week 14, the events reminder (`app/events_reminder.py`): at most once, so a crash can lose the one notice in flight and never sends it twice (tested by killing a real worker process); batches of 25 so a voice message runs in between; nothing after the midnight that ends the reminder's day. The push service is a stand-in: no phone has received a calendar reminder.
- Week 14, the calendar screens (`/calendar`, `/calendar/<id>`, `/calendar-admin`): Publish turns on only when each recording has played to the end; large Telugu text in a real browser showed four faults that 824 unit tests did not (a button off the screen, lines drawn over each other, weekday names colliding, a word cut in two). Driven in headless Chrome against the contract's mock with a test tone: no real gateway, no phone, no native reader.
- Week 14 gate (`infra/calendar/GATE_WEEK14.md`): with the real translation and voice on a throwaway stack, a render outage left the admin page saying "still being made" for ever; the gateway now reports a voice with no render job left as `tts_skipped` (tests first, 2113 gateway tests pass). The gate's three claims are NOT YET RUN: no phone, no person, no native reader.
- Review of #289: merged main and moved the first push migration onto `9c4e7a1b3d52` (one head again).
- Week 16, the calendar branch: listed `event_texts` audio in the purge's `MEDIA_USES` (M1's `app/quarantine.py`, one line and its import), so purging a held message cannot delete an event's recording.
- Week 12, the cards store: my first refusal tests were wrong in two ways the first run showed. A `rollback()` after the first refused statement also undid the card made earlier in the same transaction, so every later check updated nothing and 'did not raise'; and one test passed because of a foreign-key error, not the rule it named. Savepoints, and naming the constraint in the match, fixed both; then sabotaging two guards confirmed each is caught by exactly the right test.
- Week 12, the security pass (B1/B2): the checklist said 'CORS is already enforced never to be `*` in app/main.py' and the 'Postgres on loopback' item as open; I read the code instead of believing either, and found the first untrue (nothing rejects `*`) and the second still open. The one finding I would not have guessed was that uvicorn writes the WebSocket's `?token=` into its access log; I ran uvicorn to see it rather than argue from its docs, then wrote the fix test-first with a test that runs the real uvicorn. I could not check staging, the branch-protection settings (the API shows my account a 404), or anything live, and the document says so item by item; it is not a sign-off.
- Week 12, `webm_opus` to the AI services: after #248 (contract 0.2.0) the gateway sends a browser WebM/Opus note as `webm_opus` instead of refusing it, and the old `AI_ACCEPT_WEBM_AS_OGG_OPUS` label is kept only for an AI service not yet updated. I did not turn the flag off on staging (staging is M1's and its speech containers must run the 0.2.0 code first), and I changed the one test that said 'refused by default' rather than leaving it to pass for the wrong reason.
- Review of #256: merged main, moved the caption migration onto `9c4e7a1b3d52` (one head again), and listed `caption_renderings` audio in the purge's `MEDIA_USES`, so a purge cannot delete a card's audio.
- Week 15, the Pranam Wall contract: the brief's D1 ("1 to 15 seconds") cannot be fully enforced, because `POST /media` takes the length from the client, and D6 did not settle a pranam posted to one copy of an all-circles announcement; both were written down as decisions 71 and 76 with what the code allows. The brief's 0.34.0 had been taken that morning by the library contract (#284), so this is 0.35.0.
- Week 15, the pranam store and jobs: "one live pranam per person per announcement" cannot be a plain unique index, because an announcement sent to several circles is several messages; a pranam is filed under one copy, chosen by a SQL function that a trigger enforces. The first draft of the migration's downgrade dropped a trigger function before its table, which only a repeated upgrade and downgrade on real Postgres showed.
- Week 15, the pranam routes: the brief asked for withdraw from any state, which the phase 1 contract refused for a declined or removed pranam, so contract and mock changed with the route. A wall tile needs the time it went up, so the caller's own unshown pranam is carried on the announcement card as my_pranam and not as a tile.
- Week 15, the Pranam Wall page: drawn wholly by assets/pranam_wall.js with no Reflex State, so looking every 15 s never replaces a button or a recording; 59 jsdom tests passed while headless Chrome showed the heading unreadable on the app's dark theme background, and the app-wide voice button floats over the page (voice_command.js, not mine).
- Week 15, the pranam review page: /satsang-admin's sign-in and no Reflex State; approve opens only on the recording's own end event, so stopping half way or leaving for another does not count; a late list after sign-out and a refresh landing before a "someone else decided" answer were both real races found by reading the script after 37 tests passed. Checked in headless Chrome against the contract mock, not a real gateway, phone or moderator.
- Review of #299: merged main, moved the pranam migration onto `9c4e7a1b3d52` (one head again), and listed `pranams` audio in the purge's `MEDIA_USES`.
- Review of #300: approving your own pranam is now 403 (route, mock, contract), and one whose recording has been swept is 409 instead of a tile with nothing to play.
- Review of #323: a recording stopped by hiding the page is kept but no longer plays from the hidden phone; a tile button's spoken label follows it between Play and Stop. MP4-only iPhones are still not handled (the server has no MP4 format).
- Review of #324: on your own pranam the approve buttons are gone and the card says another moderator has to (Decline stays); the gateway's "recording is no longer there" no longer reads as somebody else having decided. The new Telugu and Hindi line is machine-written.
- Week 15 gate, the Pranam Wall with real models: the path works (PASS WITH A QUALIFIER, synthetic voices), but none of 37 Telugu recordings was transcribed in Telugu letters (Devanagari where read) and a spoken death threat was advised ALLOW with the script guard off; the guard turns that into "not checked" yet still lets a moderator publish the wrong-script words.
- Week 16, `integration/m2-week16` (never for `main`): `main` plus 27 open branches in landing order, both sides kept in every conflict, migrations in one chain to `b8d2f6a41c95`, contract 0.35.0; gateway 2726 passed and the migrations went up, down to `9c4e7a1b3d52` and up again on Postgres 16 (test stack).
- Week 16: the `main.py` shape test reads the `from app import` statement, not one line; with every waiting feature's import on it, ruff has to split it.
