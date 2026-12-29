# clients/admin-console/

**Owner:** M4 Sainathan (Stewardship, quality & pilot)
**Status:** Week-7 console. Queue, side-by-side review, release/block and
the audit trail all work, against **fixtures by default** and against the
**chat mock or the real gateway** by configuration.

Reflex-based moderator console: review queue, original/translation side by
side, one-tap release/block, audit trail. Appeals are Week 9.

## Run

```bash
cd clients/admin-console && python -m venv .venv && ./.venv/Scripts/python.exe -m pip install -r requirements.txt
```

```bash
PYTHONPATH=../.. ./.venv/Scripts/python.exe -m reflex run
```

Port **3001** — the elder app owns 3000. With nothing configured it runs on
the committed fixtures and says so in the header.

## Choosing where the queue comes from

`admin_console/source.py` holds two backends behind one protocol, picked by
the environment, not by editing code:

| Variable | |
|---|---|
| `CONSOLE_SOURCE` | `fixture` (default) or `gateway` |
| `CONSOLE_GATEWAY_URL` | e.g. `http://localhost:8002` — gateway only |
| `CONSOLE_GATEWAY_TOKEN` | the Bearer token — gateway only; never shown in the UI or in an error |
| `CONSOLE_GATEWAY_HEADERS` | optional JSON object of extra headers |
| `CONSOLE_ELDER_APP_URL` | the elder app's web address, e.g. `https://app.example.org`; the Members page's sign-in QR opens `<it>/claim#claim=<code>`, and without it no QR is made |

A bad value fails at startup naming the variable, not on the first click.
(The previous version of this README said swapping to the gateway was "a
config change". It was not: the source was built at import time and nothing
read a setting.)

**The fixtures** (`admin_console/fixtures/queue.json`, generated *from*
`contracts/chat/moderation.py`) are kept for what the mock cannot cover: a
**voice note**, and a **fail-closed hold with no pivot** — the chat mock never
queues a voice note. They mutate in memory and nothing persists across a
restart. They default to what the real gateway does today — **no sender
notice is delivered** — so the console shows the "sender has NOT been
notified" warning on every action, because that is currently true.
`FixtureQueueSource(notices_delivered=True)` shows the happy path.

**Against the chat mock** (`contracts/chat/mock/`, PR #105/#106), which
serves the same four routes with the same rules:

```bash
./.venv/Scripts/python.exe -m uvicorn contracts.chat.mock.app:app --port 8002
```

```bash
CONSOLE_SOURCE=gateway CONSOLE_GATEWAY_URL=http://localhost:8002 CONSOLE_GATEWAY_TOKEN=mock CONSOLE_GATEWAY_HEADERS='{"X-Mock-Role": "moderator"}' PYTHONPATH=../.. ./.venv/Scripts/python.exe -m reflex run
```

Send a text message containing `hold` to the mock to put something in the
queue. Its limits are its own README's: a moderator is whoever sends the
header, the pivot is a fake `[en] <text>`, there is no WebSocket push.

**Against the real gateway.** Two things are easy to get wrong:

- **`/moderation*` is routed through Caddy, and the gateway accepts only a
  signed token there**, in every `AUTH_MODE` (PR #125): a bare user id, which
  the legacy auth treats as that user, gets 401 "Moderation requires a signed
  token" before anything else runs. So `CONSOLE_GATEWAY_TOKEN` must be a signed
  one. To run the console on the server, see `DEPLOY.md`
  (`docker-compose.console.yml`).
- **The token must belong to a user whose `users.role` is `moderator` or
  `admin`**; the gateway checks the *database* role on every request. A signed
  token comes from an operator: `python -m app.tokens <user-uuid>`. The same
  token is what the console needs to play a held voice note
  (`GET /media/{id}`), which also requires a signed token since #126. What a
  token still does not do — no revocation, 30-day lifetime — is
  `services/gateway/OPEN_QUESTIONS.md` #33. Treat a moderator token as the most
  valuable credential in the system.

## Signing in as yourself (opt-in)

`CONSOLE_SIGN_IN=personal` (with `CONSOLE_SOURCE=gateway`): each admin or moderator sets up once with a single-use sign-in code and a passphrase; `CONSOLE_GATEWAY_TOKEN` is not used.
Sessions end after `CONSOLE_IDLE_MINUTES` (15) idle, 12 hours, or a restart; role changes, removals, sign-in codes, announcements and switching off examples ask for the passphrase again after 5 minutes.
`CONSOLE_STATE_DIR` holds the encrypted tokens: **put it on a volume**. Before switching, make your own code on the Members page. Gateway tokens last 30 days and cannot be revoked (demote to cut access).

**Code from your phone (optional, per person):** *My sign-in* turns on a 6-digit authenticator-app code (RFC 6238) for sign-in. A lost phone means a new sign-in code and setting up again, which switches it off. It guards the console only, not the gateway, and needs the server's clock to be right.

## Menu and roles

The menu is grouped (Review, People, Messages, System, Records); `signin/access.py` holds the groups and who may open what. With personal sign-in a moderator gets Review and *My sign-in* only, and the server refuses the rest; a page not listed there is admin-only. The role is read at sign-in, so a role change shows at the next one (the gateway applies it at once). With the shared token everyone sees every page, as before.

## Failures a moderator will actually meet

Every failure that is not a review conflict becomes a `SourceError` with a
message written to be shown as-is, and a red banner. Without it each is an
unhandled exception inside a Reflex handler: the moderator clicks Release
and nothing happens, with no word about why.

| What happened | What the moderator sees |
|---|---|
| 401 | the token was not accepted — wrong, expired, or not a signed token |
| 403 | this account is not a moderator on that gateway |
| 404 | that message does not exist (any more) |
| 5xx / other 4xx | the gateway's status and its own `detail` |
| unreachable | could not reach the gateway; check the address and the network |
| timeout | did not answer in time; **nothing was changed**, try again |
| wrong shape | the gateway may be on a different contract version |
| 409 | a **review conflict**, below — not an error |

A failed *refresh* keeps the last queue on screen with a warning rather than
blanking it: an empty list would read as "nothing is waiting", the one wrong
thing to imply when the truth is "I could not ask". A failed refresh *after*
a successful decision shows both messages; letting the second overwrite the
first would make a release that worked look like it had not.

## The queue is paged

The real `GET /moderation/queue` returns 25 items by default (100 at most)
and a `next_cursor`. `GatewayQueueSource.fetch_queue` follows the cursor to
the end. The first version made one request and dropped the cursor, so with
more than 25 held messages a moderator would clear the first page and see an
empty queue while more were still waiting — silent data loss in the one place
the product promises a human sees every hold. A server that keeps returning
the same cursor is an error, not an infinite loop.

## Three things that are requirements, not styling

Any redesign has to keep these. They come from the proposal (§7.3, §15), not
from taste.

1. **Original and English pivot are always shown together.** A moderator
   reading only the pivot is reviewing a *translation* of what the sender
   wrote, and devotional idiom is exactly where that breaks — the "I want to
   kill my ego" fixture is there to make the point. When the pipeline failed
   before producing a pivot, the console says so rather than showing an empty
   panel.
2. **A fail-closed hold looks different from a judgement.** When the
   classifier timed out or returned nonsense there is no model opinion to
   weigh; showing `confidence 0.00` as if it were a verdict would mislead the
   moderator into deferring to a machine that never answered.
3. **The notice the sender received is shown.** "Never silently" (proposal
   §15) is a promise about the sender's experience. A moderator should see
   what the sender was actually told — and `ModerationReviewOut.notice_sent`
   surfaces the case where an action stands but the notice did not go out.

## Concurrency

Two moderators can have the same item open. Every review sends
`expected_event_id`; a stale one is refused with `ReviewConflict` and the
console shows a banner and refreshes, rather than silently overwriting a
decision this moderator never saw. The real gateway answers 409 both for a
stale id and for "the message is not in a state that action accepts", so one
banner covers both.

## Tests

```bash
./.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
```

```bash
PYTHONPATH=../.. ./.venv/Scripts/python.exe -m pytest tests/ -q
```

36 tests, no network and no database. `requirements-dev.txt` adds `pytest`
and `fastapi`: the tests drive `GatewayQueueSource` against the chat mock
in-process, which is a FastAPI app, and Reflex does not bring it.

Coverage: fixtures validate against the contract; a decision appends to the
trail and leaves the queue (append-only); a stale decision is refused with the
trail untouched; the **paging loop** (three pages, no overlap or duplicates,
and a cursor-repeating server stops); every failure above reads as a
person-readable message; a failed refresh keeps the queue; and the backend is
chosen and validated from the environment, with the token kept out of the
label and out of errors.

The paging test was checked by mutation — the original bug reintroduced and
the test confirmed to fail. That check caught one test that *claimed* to cover
it but passed with the bug present; it was renamed to say what it actually
checks.

## Not done yet

- **By default the console has no login of its own** (see *Signing in as yourself*). It acts with the one token in
  `CONSOLE_GATEWAY_TOKEN`. The gateway enforces the rest (a signed token and a
  moderator or admin `users.role`, so a wrong token gets 401 or 403), but
  anyone who can open the console in a browser can use that token's powers:
  keep it on the network, not public. `docs/security-checklist.md` B5 tracks it.
  The deployment (`DEPLOY.md`) puts an HTTPS-only password in front of it; every
  action is still recorded as the token's admin.
- **A voice note's transcript is not displayed yet.** `ModerationQueueItem`
  carries `transcript` / `transcript_language` (contracts/chat 0.6.0), kept
  apart from `original_text` on purpose: one is what the sender typed, the
  other is what the machine heard, and that is the thing that can be wrong.
  The console should show the audio, the transcript and the pivot as three
  separate things.
- **CI runs these tests** (`console-tests` in `.github/workflows/ci.yml`), but
  `clients/elder-app/` is not there yet, and the job is not a required check
  until the repo admin adds it to branch protection.
- **Appeals** (Week 9) — more events on the same message plus a thread the
  sender can read.

Exemplars: "Not a problem: add as exemplar" on a held message teaches the filter that phrase and releases it; the tile shows the share of reviewed holds released in 30 days.

The Examples page (`/examples`) lists those phrases and switches one off (it asks first).

## Audit log (`/audit`)

Who did what, newest first, from `GET /admin/actions` (site admins only; read only).
Filter by person, action, name and India-time date; "Save as CSV" saves everything that matches.
It reads at most 5,000 entries and says so if older ones are left out.
Not covered: moderation decisions, thoughts, examples, bhajan actions, reasons
(`docs/design/owner-message-audit-log.md`).
## Confirm step (dangerous actions)

`admin_console/confirm.py`: a plain-words preview, a typed word, and the handler checks it.
First use: taking someone out of a circle (type `remove`), with "Put ... back" afterwards,
which restores their circle role. Only the last removal can be undone, and only until the
page is left. Both the removal and the undo are in the audit log.
## Monitor (`alerting/`)

A separate process that keeps reading the app and judges it by rules. It sends nothing yet.
Run from this folder: `python -m alerting` (`--ticks 3` to run three rounds and print).
Set `MONITOR_GATEWAY_URL`, `MONITOR_GATEWAY_TOKEN` (an admin's), `MONITOR_AI_SERVICES`
(`name=url,...`), and optionally `MONITOR_TLS` (`host:port`), `MONITOR_STATE_DIR`,
`MONITOR_INTERVAL_SECONDS` (30), `MONITOR_DISK_PATH` (`/`). Thresholds: `rules.json` in the state
folder, for example `{"queue_depth": {"warn": 10}}`. The token lasts 30 days.
The Health page shows the monitor's tiles when the console has `CONSOLE_MONITOR_STATE_DIR`
set to that same state folder.

## Home (`/`) and search

Admins land on Home: status, open alerts, what waits, today's admin changes and one search over
people, circles, held messages and the audit log. The review queue is now at `/review`, where
moderators land. Announcement text is not searchable: the audit log does not keep it.

## Status (`/status`) and Incidents (`/incidents`)

The monitor records an incident when a rule fires: start, end, worst severity. It
stays open while the check cannot be read, and says so if the monitor was not
running for part of it. Restart the monitor once so it creates the new tables.
Notes are append-only, at most 500 characters, kept in `incident-notes.db` in
`CONSOLE_STATE_DIR`, not in the gateway audit log. Status is the short view for
the liaison: admins and observers only, and "Not known" without fresh readings.

## The life of an alert

One rule has one open alert at a time. It is over only after 5 minutes of fine readings
(30 if it has returned 3 times in an hour). A critical alert nobody answers is escalated
after 15 and 45 minutes, then repeated hourly. An acknowledgement or snooze (24 hours at
most) stops that, unless the alert gets worse. Change timings under `_timing` in
`rules.json`; answer with `python -m alerting alerts|ack|snooze`. Answers are kept in
`actions.db` in `MONITOR_STATE_DIR`. Sending is below.

## Sending alerts, and hearing from Uptime-Kuma

The monitor reads these. A secret can also come from a file: add `_FILE` to its name.

| Setting | Meaning |
|---|---|
| `MONITOR_SMTP_HOST`, `_FROM`, `_TO` | email; `_TO` may list several addresses |
| `MONITOR_SMTP_SECURITY`, `_PORT` | `starttls` (default), `tls` or `none`; no password with `none` |
| `MONITOR_SMTP_USER`, `_PASSWORD` | if the mail server asks |
| `MONITOR_WEBHOOK_URL`, `_TOKEN` | JSON POST; the token goes as `Authorization: Bearer` |
| `MONITOR_KUMA_TOKEN` | 16 characters or more; turns the receiver on |
| `MONITOR_KUMA_LISTEN` | default `127.0.0.1:8790`; in a container, `0.0.0.0:8790` |

Each notice goes once per channel, in order, and is retried until it is a day old. Three
failures in a row raise an alert. `python -m alerting test` sends a test alert.

In Kuma add a notification of type Webhook: URL `http://<monitor>:8790/kuma`, content type
`application/json`, additional header `{"Authorization": "Bearer <the token>"}`. The
receiver is plain HTTP, so keep it on this machine or its private network. Kuma says
nothing when a monitor is deleted: use `python -m alerting forget kuma:<id>`.

## Alerts on phones and computers, and the bell

Set `MONITOR_VAPID_SUBJECT` (`mailto:you@example.org`) and restart the monitor; admins then
press **Turn on** under Status on each device. The monitor makes its own key (`vapid.pem`
in `MONITOR_STATE_DIR`; keep it, or every device must turn alerts on again). The console
needs write access to that folder for `push.db`.

Messages are encrypted and pass through the browser maker's push service, so the monitor
needs outbound internet, and browsers need the console over trusted https (or localhost).
Only the known push services are sent to; add another with `MONITOR_PUSH_HOSTS`. A device
stays on after its owner loses console access: turn it off on that device.

The bell in the header counts open alerts and names an unanswered serious one. It
refreshes every 30 seconds and says "not known" if the monitor stops reporting.

## The dead-man's switch (needs a second machine)

A dead server cannot report itself. On another always-on computer on the same private
network, copy the `alerting/` folder, `pip install "httpx>=0.27"`, and run
`python -m alerting.deadman` with:

| Setting | Meaning |
|---|---|
| `DEADMAN_TOKEN` | 16 characters or more, the same as on the server |
| `MONITOR_SMTP_*`, `MONITOR_WEBHOOK_*` | how it tells you; it will not start without one |
| `DEADMAN_LISTEN` | default `0.0.0.0:8791`, plain HTTP: private network only |
| `DEADMAN_SILENCE_SECONDS` | default 180; keep it well over three monitor rounds |
| `DEADMAN_REPEAT_MINUTES`, `DEADMAN_STATE_DIR` | hourly; keeps what it has said |

On the server set `MONITOR_HEARTBEAT_URL=http://<second machine>:8791/beat` and
`MONITOR_HEARTBEAT_TOKEN`. Instead of our receiver, the URL can be an Uptime-Kuma **push**
monitor's on the second machine (leave the token unset). If the second machine stops
answering, the server raises an alert about it.

Nothing restarts the receiver by itself: run it as a service (systemd or Task Scheduler).

## Alerts, history, test alert (`/alerts`) and Contacts (`/contacts`)

Administrators only. **Alerts** shows what is open, with "I am on it" and snooze. **History**
shows what was sent, who answered, and changes to the list. **Test** asks the monitor to send
a harmless alert to every channel; on the contacts list it reaches everyone, quiet or not.
The console holds no mail settings: it writes requests into `CONSOLE_MONITOR_STATE_DIR`
(`contacts.db`, `actions.db`), so it needs write access to that folder.

**Contacts** are emailed in addition to `MONITOR_SMTP_TO`, which is now optional. A person is
told from the start, or only when something serious stays unanswered for 15 or 45 minutes.
Quiet hours (India time) hold back warning emails, never serious ones; a held message is not
sent later, and History says it was held. Phone numbers are for people to call. Quiet hours
and levels apply to email only, not to the webhook or to phone and computer notifications.
The page also lists devices with alerts, and can stop one.

## Finding a member (`/members`)

Search by any part of a name, and filter by role, language or circle; the filters work
together. The gateway has no search, so the console narrows the whole list it has read.
Choosing a circle reads that circle's members. Fifty names are drawn at a time. Nothing typed
goes into the page address. "Last seen" and "active" filters need the gateway to record them.

## Adding many people (`/members/import`)

Choose a CSV file (save it as "CSV UTF-8" so that Indian scripts survive) or paste rows from a
spreadsheet. Columns: `name` (needed), `language`, `role` (elder or moderator), `circles`
(names, `;` between two). 200 people and 100 KB at most.

Nothing is added until you have seen the check and typed how many. A row with a problem is not
added; neither is a name that is already a member, unless you tick the box. **There is no
undo**: the gateway cannot delete a person. Each line then says Added, Failed or Not tried
(after three failures in a row it stops). The result is on screen only; the audit log records
each person added. Sign-in QR codes are still made one by one on Members.

The file is read in the browser: the console opens no upload endpoint.

## One member (`/members/<id>`)

Opened from a name on Members or from the Home search. Administrators only. It shows their
language, role, join date, circles, and the newest 20 admin actions about them, with the role
drop-down and a sign-in code for a new phone (both ask for the passphrase, as on Members).

It shows no messages. Moderation history, consent, suspension and signing out a lost phone need
gateway work: today a new code does not sign the old phone out.

## Many at once (`/circles/bulk`)

Reached from Circles. Add people, take people out, or move them to another circle; moving
everyone merges one circle into another (the emptied circle stays: nothing can delete it).
Choose, then read what will happen, then do it. Taking out and moving need a typed word, and
all of it asks for the passphrase again. If the circle changed since the preview, nothing
happens and the preview is redrawn.

The gateway changes one person per request, so a change can stop half-way: each person gets a
line, it gives up after three failures in a row, and a move adds to the new circle before
taking out of the old. The last change can be undone until the page is left. Each person's
change is its own audit entry.

## Announcements: several circles, saved messages

`/announce` sends to everyone or to any chosen circles. Several circles are one request each
with the same request id, so retrying a half-finished send cannot post twice. After a part
send only the circles still to go stay chosen. Someone in two chosen circles gets it twice.

Saved messages are in `CONSOLE_STATE_DIR/templates.db`, shared by all admins. Saving over a
name or removing one asks first, and only adds a row, so old wording and who changed it are
kept. That record is not on the Audit log page (that shows the gateway's log). Back the file
up with the rest of the state folder.

## Queue filters and the policy page

The review queue can be narrowed by reason, language and whether it went to a circle or one
person. Filtering hides nothing for good: it says how many of the waiting are shown. The line
above names the longest wait over the whole queue, whatever is filtered; waits are worked out
when the queue is loaded.

`/policy` shows `docs/policy-taxonomy.md` read only, to moderators and admins. The image copies
that one file in; set `CONSOLE_TAXONOMY_FILE` to use another. It is the written policy, not a
reading of what the classifier does: each held message carries its own policy version.
