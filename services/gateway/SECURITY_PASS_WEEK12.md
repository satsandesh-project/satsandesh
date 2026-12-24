# Security pass, Week 12: lanes B1 and B2

`docs/security-checklist.md` Part B, run against `main` at `aef793f` (2026-12-24) by M2's session,
read from the repository, plus a few small experiments on a laptop. **It is a read of the code and
the repository, not a penetration test, and it did not look at staging or at anyone's running
stack.** Where an item is about how staging is configured today, it says so and marks it
NOT CHECKED. **This is not a sign-off.** Part D of the checklist is left blank: signing is the
person's, not this document's.

Status words: **PASS** (the repo shows it and a test or a command did), **PARTIAL** (some of it),
**FAIL** (the repo shows it is not so), **NOT CHECKED** (cannot be known from the repository),
**FIXED IN PR** (a fix is open and not yet merged, so still FAIL on `main`).

## What was fixed, and what is open

Three pull requests came out of the pass (all test-first where there is code):

- **Tokens out of the logs** (`fix/m2-w12-redact-tokens-in-logs`): uvicorn's access log wrote the
  WebSocket's `?token=`, the QR route's invite token and the media-server hook's `?secret=`. Shown
  on a real uvicorn on 2026-12-24 (below). 13 tests, one of which runs the real uvicorn; two
  deliberate breaks each caught.
- **Close the public surface** (`fix/m2-w12-close-public-surface`): Postgres published on every
  interface of the shared host; Caddy still proxying `/ai/*`.
- **This document and a secrets-rotation runbook** (`docs/m2-w12-security-pass`).

**Done since the first version of this document:** branch protection read from the saved settings page (B1-15, B1-16); the full-history secret scan (below).

**Open, and the user's decision** (each is a behaviour change somebody relies on):

1. **The default sign-in is `AUTH_MODE=legacy`: any UUID is that user.** (B2-1, B2-4.) Combined
   with "any signed-in account may invite" (B2-4) and no rate limit (B2-3), anyone who can reach
   the gateway can make themselves an account, invite others and activate them. Signed tokens
   exist and work (`AUTH_MODE=jwt`); they are not the default and, to my knowledge, not what
   staging runs.
2. **Any signed-in account may issue invites** (B2-4). Who should: admin only? a "family" role?
3. **No rate limit on invite or activate** (B2-3).
4. **A push notification's body is the message text** (B2-7). Encrypted to the browser, but shown on
   a lock screen. Default to "New message"?
5. **No way to end a session or disable an account on the server** (B2-8), and no erasure on request.
6. **No backups, no restore drill, no backup-retention decision** (B1-11, B1-13).
7. **Floating image tags** (B1-10), **no startup guard against `changeme_*` secrets** (B1-7).
8. **Branch protection and CODEOWNERS** (B1-15, B1-16): set on 2026-12-24 (2 approvals, six checks, no bypass); a contract change still does not need all four lanes.

## B1: platform, backbone and deploy

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Public origin is HTTPS | **PARTIAL** | The base Caddyfile serves plain `:80`. `docker-compose.tls.yml` adds HTTPS on a high port with Caddy's internal CA for an IP address (`infra/caddy/tls-internal-entrypoint.sh`): browsers will warn and an elder cannot be told to click through. No real domain or Let's Encrypt anywhere. (Staging's use of it: from my notes of the staging layout, not re-probed.) |
| 2 | Postgres not reachable from outside the host | **FIXED IN PR**; FAIL on `main` | `docker-compose.yml` mapped `"${POSTGRES_HOST_PORT:-5432}:5432"`: all interfaces. The PR makes it `127.0.0.1:`; `docker compose config` renders `host_ip: 127.0.0.1`. Other stacks on the shared host set `POSTGRES_HOST_PORT` themselves; the change affects only which interface. Anyone reaching a database from another machine needs a tunnel afterwards: ask M1 and M4 before merging. |
| 3 | `/ai/*` is not a public unauthenticated path | **FIXED IN PR**; FAIL on `main` | `infra/caddy/Caddyfile` had `handle_path /ai/* { reverse_proxy ai-services:8001 }`, the Week-1 stub, called by nothing (searched `clients/`, `infra/`, `tests/`, `docs/`). The real AI services (`docker-compose.ai.yml`) publish no ports. The PR deletes the route. **Not run:** Caddy with the edited file (no Docker daemon on this laptop). |
| 4 | Nothing in the `spike` profile runs on staging | **PASS** in the repo, **NOT CHECKED** on staging | The `spike` profile (`docker-compose.yml`) only starts with `--profile spike`. |
| 5 | CORS is an explicit list, never `*` | **PARTIAL** | `CORS_ORIGINS` (from `ALLOWED_ORIGINS`, default `http://localhost`) is a list; **nothing rejects `*`**: the checklist said it is "already enforced in `app/main.py`"; it is not. `allow_credentials=True` with a wildcard list would be wrong; a one-line startup refusal is the fix (not made). |
| 6 | Logs do not record the WebSocket `?token=` | **FIXED IN PR**; FAIL on `main` | Caddy writes **no** access log (no `log` directive in the Caddyfile). uvicorn does: run on 2026-12-24 with its default settings (the Dockerfile's command), it printed `"WebSocket /ws?token=<the token>" [accepted]` and `"GET /onboarding/qr/<the invite token> HTTP/1.1" 200`. The media-server hook's `?secret=` is logged the same way (`app/satsang.py` says so in its docstring). The PR adds a filter on uvicorn's loggers: tests cover the record formats and the real uvicorn. Moving the token to a first-message frame is the other fix and a client change (M1). |
| 7 | Every `changeme_*` replaced on staging | **NOT CHECKED**; guard **FAIL** | `app/config.py` fails on a *missing* `JWT_SECRET` or `DATABASE_URL`, not on a placeholder or short one. Staging's values: not probed. A startup refusal of `changeme*` or fewer than 32 characters when `AUTH_MODE=jwt` is small but would break anyone copying `.env.example` for dev, so it is a decision (not made). |
| 8 | Rotation steps written down | **FIXED IN PR** | `infra/deploy/ROTATING_SECRETS.md`: what each secret does, what rotating it breaks, the order, the check. **Not rehearsed**; says so, with a log to fill in. |
| 9 | `deploy.sh` / `sync-all.sh` hold no credentials and need no root beyond Docker | **PARTIAL** | No secret, token or password in either (searched). `deploy.sh` does use `sudo` (installs Docker, `ufw`), by design for the first bootstrap of a host: it says "as a user with sudo". `sync-all.sh` needs only git and SSH. |
| 10 | Images pinned to a digest or exact tag | **FAIL** | `postgres:16-alpine`, `caddy:2-alpine`, `louislam/uptime-kuma:1`, `python:3.11-slim` in a dozen Dockerfiles and `debian:trixie-slim` are all floating. Pinning to digests needs registry access and a decision about who bumps them: not done. |
| 11 | Nightly encrypted backups, and a restore to a clean machine performed and dated | **FAIL** | `infra/backups/README.md`: "Status: not yet started". No script exists. See "The backup drill" below. |
| 12 | Voice originals auto-purge, with proof it ran | **PASS** in code and tests; **NOT CHECKED** live | `app/retention.py` sweeps media older than `MEDIA_RETENTION_DAYS` (30) on a timer; `tests/test_retention.py` and `test_retention_held.py` cover it. One deliberate exception: the audio of a message still **held** for a moderator is not swept however old it is (OPEN_QUESTIONS #9), so a held note can outlive 30 days until someone rules on it. A log line from staging proving a sweep ran: not looked at. |
| 13 | Backups honour the purge; retention decided and documented | **FAIL** | Undecided: the SRS lists it as open question 9. A 90-day backup would keep a 30-day-old recording. |
| 14 | A saturated CPU degrades to *queued*, not crashed or dropped | **PASS** | `app/db/base.py` sets `statement_timeout=15000` and `idle_in_transaction_session_timeout=30000`; the job queue leases for `JOB_LEASE_SECONDS=300` and retries up to `JOB_MAX_ATTEMPTS=5`. A caution from the Week 11 measurement: above about 15 concurrent plain reads the gateway stalls and the idle-in-transaction timeout ends sessions: it degrades, but not into "queued". |
| 15 | Branch protection on `main` | **PASS** (from the settings page, saved 2026-12-24 13:59) | Read from the page the user saved as a PDF (the API hides it from my account), not from a probe: a pull request is required; **2 approvals**; review from Code Owners required; the six checks (`lint-and-test`, `gateway-tests`, `ai-tests`, `console-tests`, `elder-app-tests`, `security-scans`) must pass and the branch must be up to date; **no bypass for administrators**; force pushes and deletions are off. Not ticked, for the record: dismiss stale approvals, approval of the most recent push by someone else, conversation resolution, signed commits, linear history. (This is the rule as of that minute: my PRs merged earlier this week with one approval each, so it was changed after.) |
| 16 | `CODEOWNERS` makes a contract change need all four | **PARTIAL** | `.github/CODEOWNERS` has `*` with all four members, so `contracts/` is owned by all four; with 2 approvals required, one lane's review can no longer merge it alone. **A new problem the rule creates:** `/services/gateway/`, `/infra/`, `/db/`, `/backbone/` and `docker-compose.yml` have **one** owner, M2. With "require review from Code Owners" and no bypass, a pull request that touches those paths and is authored by M2 has no one who can satisfy the owner review (an author cannot approve their own). I have not tested it; the check is to open a trivial gateway PR and look at its merge state, and the likely fix is a second owner on those lines. |
| 17 | `LICENSE` is the Apache-2.0 text | **PASS** | `LICENSE`, 11,349 bytes, Apache License 2.0 header. |

## B2: gateway identity, onboarding and sessions

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | `user_from_token` is not a stub | **FAIL** as configured; **PARTIAL** in code | `app/auth.py`, `app/tokens.py`: signed tokens exist and are strict (HS256 pinned, `exp`, `sub`, `iss`, `iat` all required, the user must exist, 30-day TTL), used in `AUTH_MODE=jwt`. The default is `legacy`, where **any string that parses as a UUID is that user** (created on first use) and any other string is a shared "stub-user-1". Staging's mode: from my notes of staging, legacy; not re-probed. Revocation: none (a stolen token lasts until it expires; changing the secret ends all). |
| 2 | Invite tokens: HMAC-SHA256, single-use, TTL, constant-time compare | **PASS** | `app/onboarding.py`: `<id>.<expires>.<hmac_sha256>`, `hmac.compare_digest`, the invite row deleted with `DELETE ... RETURNING` so two racing activations cannot both succeed, TTL default 7 days. Note: invites and session tokens share `JWT_SECRET` (the format differs, the key does not). |
| 3 | `activate` and `invite` rate-limited | **FAIL** | No rate limiting in the gateway except the voice-command route (`app/voice_command.py`). |
| 4 | Only a family member or admin can issue invites | **FAIL** | `POST /onboarding/invite` depends on `get_current_user` alone. With `legacy` auth (item 1) that is anyone who invents a UUID: they get an account, may invite, and an invite can be activated by anyone holding the QR. The pilot is meant to be invitation-only; today it is not, on any stack running the default. |
| 5 | The QR endpoint does not make the token guessable | **PASS** with a note | The invite id is `secrets.token_urlsafe(32)` and the whole token is signed. The token is in the URL path of an unauthenticated GET: now hidden in logs by the redaction PR. |
| 6 | WebSocket: bad token closes 1008 after `accept()`; subscribed only to circles the user belongs to, re-checked on membership removal | **PASS** with a gap | `app/ws.py`: `accept()` then `close(1008)` on a bad token (the reason is in `docs/DECISIONS.md`). Circle membership is checked per operation (post, delivered, sync) and a message's recipients are read from the database at send time, so a removed member stops receiving. **Not tested:** a connection that stays open across a removal. |
| 7 | Web push: VAPID private key only in the environment; payloads carry no message text | **PARTIAL** | The key is read from the environment (`VAPID_PRIVATE_KEY`), never in code. `app/push.py` puts `message.text` in the body of the push. The payload is **encrypted to the browser** (`pywebpush`, RFC 8291), so Google's and Mozilla's servers carry only ciphertext; but the text appears on the recipient's lock screen, which is the exposure that matters for an elder on a shared phone. Pushes are sent from the delivery fan-out and from a moderator's release (`maybe_push_for_message`); I did not prove that the fan-out is never reached for a held message. `/push*` is deliberately not routed by Caddy today (nothing calls it), so this is dormant on the default stack. |
| 8 | A way to end a session, and a server-side way to disable an account | **FAIL** | No logout or revocation route and no `disabled` flag on a user. Erasure on request (DPDP section 15) is not implemented and not decided (SRS open question 8). |

## An experiment worth keeping: tokens in uvicorn's log

On a laptop, on 2026-12-24, with uvicorn 0.52.3 started the way the Dockerfile starts it (default
logging) and a one-function ASGI app:

    INFO:  127.0.0.1:65319 - "WebSocket /ws?token=SECRET-TOKEN-VALUE-123" [accepted]
    INFO:  127.0.0.1:65320 - "GET /onboarding/qr/SECRET-INVITE-456 HTTP/1.1" 200 OK

The fix is tested by running the same thing with the filter installed and reading what it printed.

## The full-history secret scan (the repository is public, so this matters now)

CI's `security-scans` job only scans the commits a pull request adds (shown in its log as
`<head>^..<head>`), never the old history. On 2026-12-24 I ran gitleaks (its default rules, in Docker on the
server, read-only, output redacted) over the complete history of my checkout: **774 non-merge commits, every
branch fetched from the team repository (258) plus my own**.

- **19 findings, all of one rule (`generic-api-key`), none a real secret.** I read each matched line (long
  tokens masked in my own output): a made-up fixture token for the voice-command confirmation (7 lines), metric
  names called `p90_latency_seconds` (5), a push-subscription `auth` in a test that points at
  `http://127.0.0.1:<port>/never` (2), `SECRET=abcdefgh...` in a shell test, a fixture LiveKit token whose payload
  decodes to `{"video":{}}` and whose signature is the word "signature", a `stream_key=key` assignment, a tuple of
  route names, and an import line.
- **Not covered:** merge commits (gitleaks skips them by default; a secret introduced only while resolving a
  conflict would be missed), secret kinds the default rules do not know, the personal fork's history, files that
  were never committed, and **personal data that is not a secret**: commit author names and e-mail addresses are
  in the public history, which the ethics approval request (`docs/research/ethics-approval-request.md`) says
  nothing personal should be.
- This says nothing about **staging's `.env`** or anyone's laptop; the rotation runbook is for that.

## The backup drill

Not started in this pass; there is nothing to audit (item 11). It is its own piece of work: a
script that dumps and encrypts the database and the media, a restore into a clean container, a
check that the restored data matches, and a dated line saying so. **A restore to a clean *machine*
cannot be done from this laptop or from my folder on the shared server**: the closest honest drill
is a restore into a fresh container, and the document that records it must say that is what it was.

## Not covered by this pass

Staging's actual configuration (nothing on a running stack was read except my own throwaway ones; branch protection was read from a page the user saved),
a live penetration test, the AI services (B4, M3), the elder client (B3, M1), stewardship (B5, M4),
dependency CVEs (Part C: `pip-audit` runs in CI as report-only, #254), and secrets handling on
people's laptops.
