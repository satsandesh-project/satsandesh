# Design decisions — `contracts/chat/` and `contracts/chat/mock/`

Decisions made unilaterally while this was unblocked-but-unreviewed.
Anything here is a candidate for "why did you do it this way" in PR review
— that's the point of writing it down before the meeting, not after.
Mirrors `services/ai/DECISIONS.md` in spirit; the three decisions the task
specifically called out (polymorphic target, client- vs server-generated
ids, sync cursor scope) are written up in `README.md` instead, with the
reasoning a consumer actually needs; this file covers the rest.

## 1. Mock lives inside `contracts/chat/mock/`, not `services/gateway/mock/`

`services/ai/mock/app.py` sits under the *owning service*
(`services/ai/`), with `contracts/ai/` staying a pure data-shape package.
`contracts/chat/mock/app.py` breaks that pattern — the mock is inside the
contracts package itself. This was an explicit instruction for this task,
not a choice made to match convention, so it's flagged here for visibility
rather than silently deviating from the sibling package's layout.
Consequence: `contracts/chat/` has a runtime dependency (FastAPI) that
`contracts/ai/` does not; the actual chat *models* (`common.py`,
`messages.py`, `circles.py`, `envelope.py`, `errors.py`) remain
dependency-free Pydantic, same as `contracts/ai/`.

**Reversal cost:** Low. A file move (`app.py` to
`services/gateway/mock/`) plus fixing the uvicorn invocation and any
relative imports. No wire shape changes, nothing a consumer of the mock
observes from outside the process.

## 2. Tests live in `services/gateway/tests/`, not inside `contracts/chat/`

`services/ai/DECISIONS.md` #11 keeps all tooling config and tests inside
the owning *service* directory, leaving `contracts/` and `services/` as
plain namespace packages with no `pyproject.toml`, `conftest.py`, or
`.gitignore` of their own beyond a bare `__pycache__` ignore. `contracts/chat/`
follows that same rule even though its mock lives inside the contracts
package (decision #1 above): `services/gateway/pyproject.toml` already has
every dependency the chat tests need (`pydantic`, `fastapi`, `httpx`), so
adding a second packaging setup inside `contracts/chat/` would be pure
duplication for no gain. Test files are prefixed `test_contracts_chat_*`
to stay distinguishable from `services/gateway/`'s own `app/` tests in the
same directory.

**Reversal cost:** Low. Moving the test files back under
`contracts/chat/` and giving it its own `pyproject.toml`/`conftest.py` is
mechanical and additive — no behavior change, no consumer impact. It's
slightly more than a pure file move only because it requires standing up
the packaging surface this decision explicitly avoided duplicating.

## 3. Server-assigned `id` is a time-sortable id (UUIDv7), not random UUIDv4

`MessageIn.client_msg_id` is typed `UUID` (any client library can generate
one; validation catches malformed values immediately). The server-assigned
`id`, by contrast, stays a plain `str` on the wire — that part was never in
question, same reasoning as `contracts/ai/common.py`'s `AudioRef.uri`
staying an unconstrained string until a storage layer is chosen (see
`services/ai/DECISIONS.md` #10). What *was* left open is what value the
server puts in that string. It's closed now: a time-sortable id (UUIDv7),
not a random UUIDv4.

I own the Week 2 data model, and this choice determines what Week 3's sync
can do with a cursor — deciding it now, before either exists, is cheaper
than discovering the constraint after the schema is built (see reversal
cost below).

**Coupling to the sync cursor:** `SyncRequest`/`SyncBatch`'s `since`
parameter (`README.md` design decision #3) means "give me everything after
this point." What "this point" *is* depends entirely on the id scheme:

| | (a) random UUIDv4 | (b) time-sortable id (UUIDv7 / ULID) |
|---|---|---|
| Ordering source | `created_at` column — `id` carries no order information | `id` itself — generation order ≈ sort order |
| Cursor shape | Composite `(created_at, id)`; `id` is only a tiebreaker, `created_at` alone isn't unique enough to page on | Scalar: `id` alone |
| Index | `(target_type, target_id, created_at, id)` — three columns; the query needs row-value comparison (`(created_at, id) > (last_created_at, last_id)`, native in Postgres, manual `OR`-chains elsewhere) | `(target_type, target_id, id)` — two columns; a plain `id > since` range scan |
| Wire cost | `since` must carry both fields, so `SyncRequest` needs a second cursor field and the client stores/replays a pair, not one token | `since` is the last `id` the client already has — the same string it already stores per message, nothing new to add |
| Clock skew | Two app-server instances (or an NTP correction) can assign `created_at` values that don't reflect real cross-process insertion order; a `since=` comparison against `created_at` silently *skips* a message stamped "in the past" relative to the cursor, not just misorders it | Skew still exists (the id embeds the *generating* server's clock) but is bounded to inter-node clock drift, not however far apart two independently-sourced `created_at` values land — ordering is a property of the id itself, not a second field that can disagree with it |
| Identical timestamps | Real: DB timestamp precision (ms) plus bursty sends (batch imports, several messages in one request) produce exact `created_at` ties. Correctness depends on *every* query and index consistently using `id` as the tiebreaker — page on `created_at` alone once, and tied rows get dropped or duplicated across pages | Ties inside the same millisecond are broken by the id's own trailing bits (UUIDv7's sub-ms `rand_a`/`rand_b`, or ULID's monotonic-variant per-ms counter) — the tiebreaker already lives in the one column being sorted, not a second column the query layer has to remember to add |

**Recommendation: UUIDv7 over ULID.** `client_msg_id` is already a
standard `UUID` on the wire; keeping the server `id` in the same type
family (a different version byte, not a different shape) means one id
family for both fields instead of "UUID for one, a 26-char base32 string
for the other." Python's stdlib `uuid` module doesn't gain `uuid7()` until
3.14; this repo pins `>=3.11` (`services/gateway/pyproject.toml`), so Week
2's implementation needs a small third-party generator (`uuid6`,
`uuid-utils`) rather than stdlib — a Week 2 implementation detail, not a
contract-shape blocker, since the wire type is `str` either way. ULID
would be the fallback only if the data layer later wants a non-UUID-shaped
sortable string for some other reason (case-insensitivity, a shorter
external identifier); nothing today pushes toward that.

**Consequence for Week 2 and Week 3:** Week 2's `id` column is generated
server-side as UUIDv7 at insert time (never client-supplied, consistent
with `README.md` design decision #2 on `client_msg_id` vs `id`), indexed as
`(target_type, target_id, id)` — no `created_at` in the sync index. Week
3's sync treats `since` as the last message `id` the client holds, full
stop; no `created_at` tiebreaker field gets bolted onto
`SyncRequest`/`SyncBatch` later, because there's no ordering gap left for
it to patch. A schema or sync design built against `created_at` as the
sort key is designing against a shape this contract no longer has —
flagging that now so Week 2 and Week 3 build against the same assumption.

**Reversal cost:** High, once real data exists. The id scheme is baked
into every row at generation time — switching later isn't a config flip,
it's a one-time backfill (re-deriving order for existing rows, only
possible if `created_at` was *also* kept as a fallback column) or living
with pre- and post-migration ids sorting inconsistently against each
other. Every client holding a `since` cursor from before the switch has to
re-sync from scratch, not resume. Before Week 2's schema exists and before
any client holds a stored cursor is the cheap window for this decision —
which is the actual reason to settle it now instead of deferring it.

## 4. No `User`-shaped type in this contract at all

The task asked to reuse `services/gateway/app/models.py`'s `User` "if it
fits." It doesn't — for a layering reason (`services/ai/DECISIONS.md` #11
establishes zero dependency from `contracts/` on any `services/` package;
importing `app.models.User` here would invert that, and `services/gateway/`
will eventually import `contracts/chat/` too, making it circular) and a
field/shape mismatch (`app.models.User` carries `role`, an authorization
concept a chat payload shouldn't leak).

An earlier draft of this package defined a decoupled `UserRef` projection
as the replacement. That was removed: nothing in `MessageOut`, `Circle`,
or `Membership` embeds a user object — every route in the current table
references people by bare `id` string (`author_id`, `created_by`,
`user_id`) — so `UserRef` had no caller and no route exercising it, the
same standard `services/gateway/`'s Week 1 review applied to
`ConnectionManager.send_to_user`/`.broadcast`. If a future route (e.g. a
member-listing endpoint, see `OPEN_QUESTIONS.md` #4) actually needs to
return user display info inline, define the type then, against a real
caller — not now, speculatively.

**Reversal cost:** Low. Adding a display-projection type back is purely
additive — nothing currently depends on its absence, and the earlier draft
was removed cleanly with no wire footprint left behind. The cost is in
designing the type against a real caller when one shows up, not in undoing
anything today.

## 5. `contracts/chat/` does not import `contracts/ai/`

`MediaRef` (this package) and `AudioRef` (`contracts/ai/common.py`) cover
overlapping ground — both reference stored media by URI. `contracts/chat/`
deliberately does not import `contracts/ai/common.AudioRef` or
`contracts.ai.language.LanguageCode` (used loosely for `source_lang`)
despite the overlap.

**Why:** the two contract packages are owned and versioned independently
(see `CONTRACTS_VERSION` note in `common.py`). Importing across them would
mean a `contracts/ai/` shape change could force an unrelated version bump
or breaking change onto `contracts/chat/` consumers, for a coupling that
buys nothing — `MediaRef` here doesn't need `AudioFormat`'s enum or
`AudioRef`'s sample-rate/duration precision, and `source_lang` doesn't need
`LanguageCode`'s closed three-language enum, since a text message's source
language is metadata for the AI pipeline to interpret, not something this
contract enforces. If the two are later found to need the exact same
shape, promoting a value object to a third, shared package is a smaller
change than un-coupling two packages that were never meant to depend on
each other.

**Reversal cost:** Medium. Adding the import later is a small code change,
but it re-litigates the "independently versioned" invariant the
`CONTRACTS_VERSION` note in `common.py` documents — every subsequent
`contracts/chat/` change would then need to consider whether it also
bumps or is bumped by `contracts/ai/`'s version, a process change, not
just a code change. Anyone who built against the two packages having zero
coupling would need to re-audit that assumption.

## 6. `MessageStatus` is a separate enum from `contracts.ai.moderation.ModerationAction`

`ModerationAction` (`ALLOW`/`NUDGE`/`HOLD`/`BLOCK`) is what a moderation
decision *recommends*. `MessageStatus` (`pending`/`delivered`/`held`/
`blocked`/`failed`) is the chat-level delivery lifecycle a client renders
(spinner, checkmark, "awaiting review" banner). They're related — a
`BLOCK` decision is expected to drive a message to `blocked` — but not
identical: `MessageStatus` also covers states moderation has no opinion on
(`pending` while transcription/translation is still running, `failed` on a
pipeline error that has nothing to do with content). Keeping them separate
means the gateway's status-transition logic can consume a
`ModerationDecision` as one input among several, not treat it as the
literal wire value the client sees.

**Reversal cost:** Medium. Merging the two enums later (e.g. making
`MessageStatus` derive directly from `ModerationAction`) would require
re-deriving the non-moderation states (`pending`, `failed`) from something
else, and any client rendering logic keyed on today's five-value enum
would need remapping. Low cost to keep them separate as they are now; the
real, unresolved cost is the *mapping* between the two enums, which this
decision only sketches informally (`BLOCK` → `blocked`) rather than
specifying in full — see `OPEN_QUESTIONS.md` #8, left open deliberately
since it's M4's (moderation) and the client's call, not mine alone.

## 7. Sync cursor trade-off (expands on `README.md`'s design decision #3)

Per-conversation cursors mean a client resuming after being offline for a
while must call `GET /messages` (or send `sync.request`) once per
conversation it cares about, not once globally. This was accepted as the
right trade-off for the reason in `README.md` (a global cursor can't
express per-conversation read state) — see `OPEN_QUESTIONS.md` for whether
a bulk "sync every conversation I'm a member of" convenience endpoint is
worth adding on top, without changing the per-conversation cursor
semantics underneath it.

**Reversal cost:** High. Switching to a single global per-user cursor
after clients have integrated against `(target_type, target_id, since)` is
a breaking wire-contract change (query params, WS frame shape) that also
needs a new server-side aggregation model — a unified ordered feed across
circles and DMs, not a schema tweak. Every client built against
per-conversation `GET /messages` calls, and any stored per-conversation
cursor state, would need a migration path. Infrastructural, same class as
decision #3 — which is why the bulk-endpoint question stays in
`OPEN_QUESTIONS.md` rather than getting settled here.

**Storage-layer footnote:** "per-conversation" here was written before it
was checked against a two-party DM specifically — `target_id` alone names
a circle fine but not a DM (see the storage note on `README.md`'s decision
#3 and `docs/SCHEMA_DRAFT.md` design question #1a). Resolved storage-side
with a server-derived `conversation_id`; nothing above changes as a
result.

## 8. Enum, not a bare string, for every closed set

`TargetType`, `MessageKind`, `MessageStatus`, `FrameType`, `ErrorCode`, and
`MembershipRole` are all closed Pydantic enums. Same reasoning as
`services/ai/DECISIONS.md` #2: a typo fails at the contract boundary
instead of silently mis-routing a message downstream. `source_lang` is the
one deliberate exception — see decision #5 above for why it stays a free
string instead of reusing `contracts.ai.language.LanguageCode`.

**Reversal cost:** Low to loosen, medium to re-tighten. Enum → free string
is backward compatible (every valid enum value is still a valid string, no
consumer breaks) so dropping the enum later is cheap. Going the other way
— after arbitrary strings have already been sent and stored — is not:
whatever violates the closed set would need cleanup before the enum could
be reimposed without breaking existing data.

## 9. `contract_version` lives on top-level payloads only

`VersionedModel` is the base for every request/response/frame-data model,
but not for nested value objects (`MediaRef`). Same reasoning as
`services/ai/DECISIONS.md` #5 — a `MediaRef` embedded inside a `MessageIn`
is never validated or transmitted standalone, so its own version stamp
would be noise.

**Reversal cost:** Low. Adding `contract_version` to `MediaRef` later is
additive — give it a default and old payloads without the field still
parse. Mechanical model change, no route or behavior change required.

## 10. `kind`/payload consistency is enforced by the model, not left to callers

`MessageIn` rejects `kind: "text"` with no `text`, and `kind: "voice"` with
no `media_ref`, via a `model_validator`. This was chosen over documenting
the constraint and trusting callers to honor it, so a malformed request
fails at the contract boundary (a 422 from the mock) instead of reaching
the service layer with an ambiguous "voice message with no audio" state to
handle.

**Reversal cost:** Low to change the code, but not free. Deleting the
`model_validator` is a one-line change, but it silently reopens exactly
the ambiguity — a voice message with no `media_ref` reaching the service
layer — that this decision exists to keep out. The cost isn't in the
diff, it's in reintroducing the bug class the validator was written to
prevent.

## 11. `CircleCreate`/`MembershipCreate` are separate models from `Circle`/`Membership`

Server-assigned fields (`id`, `created_by`, `created_at`, `circle_id`,
`joined_at`) are absent from the `*Create` request models entirely, rather
than present-but-ignored-if-sent. A client cannot construct a request that
claims a `created_by` or `id` — those come from the authenticated caller
and the URL path respectively, not the body, so they can't be spoofed by
sending a plausible-looking value.

**Reversal cost:** Medium. Merging the `*Create` models back into
`Circle`/`Membership` (present-but-ignored-if-sent) reopens the spoofing
surface this decision closed — every route handler that currently trusts
"if it's on the `*Create` model, it's not attacker-controlled" would need
re-auditing, not just a type merge.

## 12. No new root-level packaging files

Consistent with `services/ai/DECISIONS.md` #11: no root `pyproject.toml`,
`pytest.ini`, or `.gitignore` was added. `contracts/` remains a PEP 420
namespace package (no `__init__.py` at that level); `contracts/chat/`
itself has one (empty), matching `contracts/ai/__init__.py`. All new
tooling (fixture generator, tests) lives inside `services/gateway/`, which
already owned the only `pyproject.toml` this task's scope allowed touching.

**Reversal cost:** Low. Adding `contracts/chat/pyproject.toml` later, if
the mock ever needs to be pip-installable standalone, is additive — it
doesn't require undoing anything, since tests and tooling already work
from `services/gateway/` today.

## 13. `MediaRef.uri` is constrained to a scheme-qualified shape, not one specific scheme

`uri` was a bare, unconstrained string because nobody owned storage yet
(the field's own history — see `contracts/ai/common.AudioRef`'s identical
starting point and `services/ai/OPEN_QUESTIONS.md` #2, which asked for
exactly this). Now that this package owns the media surface, `uri` must
match `<scheme>:<something>` (validated via `common.validate_media_uri`,
shared with `MediaUploadOut` in `media.py`) — a bare filename or path is
rejected.

**Why not pick one scheme (e.g. always `s3://` or always a local path)?**
Dev and staging would disagree about it, and pinning the contract to one
storage backend's URI shape would make swapping backends a contract
change instead of a server-side implementation detail — exactly the
trap `services/ai/OPEN_QUESTIONS.md` #2 was trying to avoid by asking for
"a validated URI scheme" rather than a hostname/bucket/path shape.

**What this package's own mock actually hands out:** `media:<opaque-id>`
— a scheme this package defines and owns, not a storage backend's. This
mirrors `MessageOut.id`'s own precedent (decision #3): kept opaque so the
service layer can change how it's generated, or what it points at,
without a contract change. `GET /media/{id}` resolves it; the id is
never assumed to be a filename, a database key, or anything else a real
backend happens to use internally. A real (non-mock) implementation is
free to keep using `media:` (and resolve it itself) or switch `uri` to a
different scheme entirely (`s3://...`, a signed URL, whatever) — the
validator only requires the shape, not this specific choice.

**Reversal cost:** Low to loosen further (removing the constraint is
backward compatible — any valid scheme-qualified uri today stays valid).
Medium to tighten to one specific scheme later, if the team ever wants
to standardize the whole fleet on one backend — every uri stored under a
looser scheme would need auditing or migrating.

## 14. `MediaRef.format` / `MediaUploadOut.format`: a separate `AudioFormat` enum, not an import of `contracts.ai.common.AudioFormat`

Same blanket rule as decision #5 (this package doesn't import
`contracts/ai/`) plus the same reasoning as decision #6 (`MessageStatus`
kept separate from `ModerationAction`): the two contract packages are
independently versioned, and coupling them would force one package's
churn onto the other. `contracts.chat.common.AudioFormat` matches
`contracts.ai.common.AudioFormat`'s three values one-for-one
(`WAV_PCM16`, `OGG_OPUS`, `MP3`) and adds a fourth, `WEBM_OPUS` — the
container a browser's `MediaRecorder` actually produces in Chrome/Edge,
which `contracts/ai/`'s enum does not have.

**Declared, not sniffed:** `format` is a required field, not inferred
from the uploaded bytes — same philosophy as `contracts.ai.common.AudioRef.format`
and `MessageIn.kind`: a caller states what something is, and the contract
boundary can validate against a closed set, rather than every consumer
re-implementing content-sniffing to find out.

**The cross-lane question this leaves open, deliberately unresolved
here:** whether `contracts/ai/`'s ASR service (`services/ai/`, PR #52)
ever gains its own `WEBM_OPUS` value, or whether a transcode step
normalizes chat-side `webm_opus` into an AI-pipeline-recognized format
before it's ever sent there. That's `services/ai/`'s call, or a Week 7
orchestrator decision — see `OPEN_QUESTIONS.md` #9. Adding `WEBM_OPUS`
here doesn't require or assume either answer; it just names what a
client actually uploads honestly, which is this package's job regardless
of how the AI pipeline eventually consumes it.

**Reversal cost:** Low to add more values later (additive, no consumer
breaks). Medium to remove `WEBM_OPUS` if the team decides against ever
storing raw WebM (every existing reference to it would need auditing).

## 15. `MessageOut` gains `media_ref`; `CONTRACTS_VERSION` bumped to `0.2.0`

Closes `OPEN_QUESTIONS.md` #1: a `kind: "voice"` message previously had
no read-side way to say where its audio is — `MediaRef` only ever
appeared on `MessageIn`. `MessageOut.media_ref` is `None` for a text
message; for a voice message, it's whatever `MediaRef` the storage layer
resolved at write time — not guaranteed to be byte-identical to what the
client uploaded, since a backend may transcode before persisting (see
decision #14's cross-lane note). `MessageStatusOut` deliberately does
NOT gain this field — it's a status-only push frame, not the whole
message, and adding it there would be scope creep beyond what
`OPEN_QUESTIONS.md` #1 actually asked for.

This, together with decisions #13 and #14 (a required `format` field and
a constrained `uri` on `MediaRef`), is a real shape change, so
`CONTRACTS_VERSION` moves `0.1.0` -> `0.2.0`. `OPEN_QUESTIONS.md` #6 (bump
policy) is still genuinely unresolved — this bump doesn't claim to be
"minor" in a semver sense the team hasn't agreed to yet, it's just a
visibly different version string for a payload shape that changed.

**Reversal cost:** Low to drop `media_ref` from `MessageOut` again
(no consumer that doesn't already handle "field absent" breaks, since
`None`/absent both parse the same way on an optional field). The
`CONTRACTS_VERSION` bump itself isn't reversible in the sense that
matters — once published, going back to `0.1.0` would just be confusing,
not unsafe.

## 16. Renderings are embedded in `MessageOut`; `CONTRACTS_VERSION` bumped to `0.3.0`

Week 7. The orchestrator turns one message into one version per receiver
language (transcribe -> pivot -> moderate -> render); a receiver screen
needs those versions. `MessageOut.renderings` carries them
(`contracts/chat/renderings.py`): a list of `Rendering` — `language`, `text`,
optional `audio` (a `MediaRef`), optional `degraded_reason`.

**Why embedded, not a second endpoint or a separate WS frame.** The pipeline
runs *before* delivery — a message that moderation holds or blocks is never
sent — so when a receiver can first see a message its renderings already
exist. Embedding means a `message.new` frame or one sync page carries
everything the receiver screen needs: no per-message follow-up request on the
flaky networks the pilot targets, and the offline-sync path gets renderings
without a second code path. A separate endpoint would add N requests to a
sync of N messages; a separate frame type would add a state ("message arrived,
renderings not yet") that the delivery gate makes unnecessary. The cost is
bytes on every sync page — bounded by decision below.

**Rendering rules, and why each is in the model rather than left to callers:**

- `language` is a validated bare primary subtag (`^[a-z]{2,3}$`), not
  `contracts.ai.language.LanguageCode` (decision #5) and not a free string. A
  client matches it against `preferred_language`; `hi-IN` vs `hi` would
  silently never match and show the original with no error anywhere.
- `text` is never empty. The render service reports `""` for a silent note;
  the orchestrator omits that rendering instead of giving a client a blank
  bubble to special-case.
- One field, `degraded_reason`, not a `degraded: bool` plus a reason: two
  fields can disagree, one cannot. `None` means complete. (The moderation
  contract's `degraded` is a bool because a moderator only needs "fail-closed
  or not"; a receiver needs to know *what is missing*.) Values mirror
  `contracts.ai.common.DegradedReason` minus `none`, duplicated rather than
  imported, with a drift-guard test — same pattern as the moderation enums.
- `text_only` / `tts_skipped` cannot carry `audio`. A rendering claiming "no
  audio" while carrying some leaves a client guessing which half to believe.
- At most `MAX_RENDERINGS_PER_MESSAGE` (8), one per language.
  `docs/security-checklist.md` Part A requires an upper bound on anything
  that fans out; v1 has three languages, eight leaves room for the stretch
  ones without letting a bug put an unbounded list on every sync page.

**Deliberately absent:** the English pivot (a moderation input, not
receiver-facing — moderators get it via `ModerationQueueItem.pivot_text_en`),
and model versions (audit/eval data the gateway stores; a receiver has no use
for it, and putting it on every sync page costs bytes for nothing). A
rendering for the message's own language is not produced — by convention, not
enforced, since a `Rendering` cannot see its message: a receiver in the
sender's language uses the original, which is already on the message.

`MessageStatusOut` does not gain renderings — it is a status-only push frame
(same call as decision #15).

`CONTRACTS_VERSION` moves `0.2.0` -> `0.3.0`: additive and defaulted to
empty, so an older payload without the field still parses and an older
client ignores the new key (checked against the elder-app, which reads
message fields as plain keys) — but it is still a shape change and still
gets a visible bump (`OPEN_QUESTIONS.md` #6 remains open).

**Consequence for the gateway (not this package):** a rendering's `audio` is
fetched through `GET /media/{id}`, and the real gateway's download rule
(`user_can_fetch_media`) only knows a media object via
`messages.media_object_id`. Rendering audio belongs to no message that way, so
that rule needs extending when renderings are stored — otherwise the
receiver is refused the audio the contract just promised.

**Reversal cost:** Low to remove (`renderings` defaults to empty; a consumer
that never read it is unaffected). Moderate to change `degraded_reason`'s
vocabulary once M1 branches on its values.

## 17. `MessageOut.transcript` / `transcript_language`; `CONTRACTS_VERSION` bumped to `0.4.0`

Closes the first of the renderings open questions (raised on #83, answered
there by M1). A voice message's `text` is `null` by design (it is what the
sender *typed*), so a receiver in the sender's own language was handed audio
and nothing to read -- an accessibility gap for elders who find audio hard to
follow, while the pipeline's ASR transcript was computed anyway and then lost
on the read side.

**Decision: a separate field pair, not a source-language rendering.** The
alternative (let `renderings` include an entry for the source language whose
`text` is the transcript and `audio` is `null`) reuses what exists but breaks
the rule that a rendering is derived from the English pivot. The transcript is
a different thing -- what ASR heard, before any translation -- so it gets its
own name.

Rules in the model: `transcript` and `transcript_language` are set together or
not at all (text with no language can't be matched against a reader's
preference; a language with no text is a claim about nothing); voice messages
only; non-empty; `transcript_language` is the same bare primary subtag as
`Rendering.language` (the shared `LANGUAGE_PATTERN`). A pending voice message
has none yet. Additive, default null -- an older payload still parses.

Also recorded from the same review: v1 renders only the languages the
recipients prefer (avoids tripling speech synthesis on the shared server; the
receiver screen only offers languages present in `renderings`), and
renderings fixed at delivery is acceptable for v1.

**Not decided here:** `ModerationQueueItem.original_text` (M4's) is still
`null` for a voice note. A moderator would plausibly want the transcript too;
that is M4's shape to change.

**Reversal cost:** Low (default null; a consumer that never read it is
unaffected).

## 18. `GET/PATCH /me/settings`; `CONTRACTS_VERSION` bumped to `0.5.0`

The elder app has called these since Week 5 and failed soft because the gateway had no
such route. `contracts/chat/users.py` is the shape it already sends and reads, so the client
needs no change. No existing payload changed; the bump is for the new ones.

**Omitted vs null.** PATCH keeps the two apart (`model_fields_set`): omitted = leave alone,
explicit null = clear. The client depends on it -- an emptied quiet-hours `<input type=time>`
must clear the stored time, not leave the old one. Two fields cannot be cleared
(`preferred_language`, `tts_on`: NOT NULL in the database), so an explicit null for either is
refused as a client bug rather than quietly ignored.

**What the contract does not validate, and why.** Whether a language is one the pipeline can
render needs `contracts/ai/` (this package must not import it, #5); whether a timezone is a
real IANA name needs the tz database, which lives with the gateway. Both are checked in the
route and answer 422 -- a well-formed `ta` would otherwise be stored and silently skipped by
the orchestrator, and a bogus zone would raise inside a push instead of here.

**`tts_on` is a strict bool.** The client sends JSON `true`/`false`; a lax bool would turn
the string `"false"` into `False` and `"yes"` into `True` and hide a client bug.

**Quiet hours need a timezone to do anything.** `app/push.py::is_quiet_hours` returns False
for a user with no timezone (it cannot compute local time and refuses to assume UTC). The
client does not send one yet, so today a saved window is stored and never enforced. `timezone`
is therefore part of this contract (optional, settable, clearable) even though no client sends
it -- see the gateway's OPEN_QUESTIONS #28.

**Reversal cost:** low (new routes and models; a client that never calls them is unaffected).

## 19. The chat mock serves the moderator console's routes

M4's console is built against this mock until Week 8 (issue #65), and the mock had no
moderation routes, so there was nothing to build against. It now serves the four routes of
`contracts/chat/moderation.py`, with the real gateway's rules (only `held` messages queue,
moderator-only, 409 on a stale `expected_event_id` or a message that is not waiting, every
decision appends an event, keyset cursor).

**Where a mock cannot be honest, it says so instead of pretending:** a moderator is whoever
sends `X-Mock-Role: moderator` (no role table); the classifier is the existing `hold`/`block`
keyword trick; a release sends no WebSocket push; `notice_sent` is always false. Non-UUID mock
identities map to a stable UUID, because the contract's ids are UUIDs and the mock's default
user is `mock-user-1`.

No payload changed, so `CONTRACTS_VERSION` stays `0.5.0`.

**Reversal cost:** none (mock only).

0.34.0 — library: curated sharing library (admin and elder reads)

0.37.0 — well-being check-in and japa counter (contracts/chat/checkin.py, `/checkin*`, `/japa*`,
and the mock). 0.36.0 is the seva board's (#298). **Check-in:** off by default, deadline "11:00";
one tap per local date, and a second tap answers the first. Enabling needs an accepted contact
(409 "Choose a person who has said yes first"); disabling always works. **Contacts must consent:**
an elder names up to 3 existing users, only the named person accepts or declines, either side can
remove, and a declined or removed contact is never alerted and no longer sees earlier alerts.
**Alerts:** a missed check-in is sent once per elder per date (a unique constraint on elder and
date in the gateway), to the contacts accepted at that moment; with none, no alert is made. A
contact sees only alerts sent to them, and no route gives anyone another person's check-in history.
**The job** reads the scheduler: the gateway runs it from its own scheduled background work, not
from a request. **Time zone:** the deadline and every `local_date` are in the elder's local time.
The gateway must state which time zone field it uses; the existing one is `users.timezone` (IANA,
nullable), which the digest and the daily thought read with a default zone when it is empty.
**Japa:** private to its owner, at most 1080 in one request, week from Monday; the payloads have no
field that compares one person with another. A retried `POST /japa` adds again.
**Erasure and "My data":** check-in settings, taps, contacts (in both directions), alerts and japa
counts must be covered by the merged erasure and "My data" work when the gateway stores them; that
work and its export payload are not changed here. **Audit:** there are no audit action names,
because no moderator or admin can read or change any of this. **Also added** beyond the routes
asked for, so that a screen can be built: `GET /checkin/settings` and `GET /checkin/contacts`.
The mock has no time zones (it uses UTC) and no job: it makes a missed alert when a contact reads
`GET /checkin/alerts` after the deadline.
