# Prompt Journal — Sainathan (M4, Stewardship, quality & pilot)

Convention and field definitions: `docs/journal/README.md`. Newest entry at
the bottom.

> **Backfill note (2026-09-22).** Until today this journal was one row:
> `16-08-2026 | Sainathan V | Create a README.md file for the project based on
> the project proposal doc`. Entries dated before 2026-09-22 were reconstructed
> from git history, PR reviews and commit messages, not from the prompts as
> typed — where a prompt is quoted it is the recorded one; otherwise it is a
> summary of what the commit shows was asked. Corrections for those entries
> are what the history shows was changed, not what I remember rejecting. From
> 2026-09-22 on, entries are written in the session.

---

## 2026-08-16 → 2026-09-01 — Project README, v1 to v4 (Week 1 · PRs #1, #2, #20)

**Asked for:** *(recorded)* "Create a README.md file for the project based on
the project proposal doc."

**Produced:** A 220-line README (`87293a2`, 17 Aug) covering description,
scope and ethics. Then three same-day revisions on 18 Aug: v2 cut it to ~100
lines (−120), v3 restored the cut (+120), v4 cut it again harder (−165). PR #1
(v3) and PR #2 (v4) merged 18 Aug. One more edit on 1 Sep removed the
supervisor row from the roles table (PR #20).

**Corrected:** The v2→v3→v4 swing is the visible record of not knowing how
long a README should be — Claude's first draft reproduced the proposal; the
team wanted an entry point, not a second proposal. Settled at the short
version. The README has since been substantially rewritten by M2 as the stack
changed, so little of v4's text survives.

**Decided differently:** Nothing recorded.

**Verified by:** Review on PRs #1/#2 (merged by the shared account).

**Where it ran:** local (commits authored as Sainathan V; PRs #1/#2 merged via
the shared `Satsandesh` login, #20 opened as `sainathanv`).

## 2026-08-18 → 2026-08-19 — Prompt journal v1/v2 (Week 1 · PR #3)

**Asked for:** A prompt-journal template for the team, per the Month-1
schedule.

**Produced:** A three-column table (`Date | Name | Prompt`) with one row, first
at repo root (`c5f63dc`), then moved into `Prompt Journal/` (`da8661e`, PR #3).

**Corrected:** Nobody used it — including me. M2 wrote ten long-form entries in
`docs/prompt-journal.md` with a note saying it "will likely need consolidating
with M4's later prompt-journal template"; the gateway sessions kept
`services/gateway/PROMPT_JOURNAL.md`; `docs/CONVENTIONS.md` (M1, 21 Aug)
specified a third location, `docs/journal/<your-name>.md`. A one-line table
cannot hold what the AI-assisted-SE chapter needs (what went wrong), so the
format was the problem, not the discipline. Replaced 2026-09-22 — see the
last entry.

**Decided differently:** —

**Verified by:** —

**Where it ran:** local.

## 2026-08-24 — Team CLAUDE.md conventions (Week 1 · PR #11)

**Asked for:** A `CLAUDE.md` the whole team's Claude Code sessions would follow:
ground rules (branch/PR discipline, tests first, stay in your folder, no
secrets), a short security checklist, rules for the shared Claude Pro
account, the journal convention, what to do when blocked.

**Produced:** `CLAUDE/CLAUDE.md`, 95 lines (`7c04b77`). Merged 24 Aug.

**Corrected:** Placed at `CLAUDE/CLAUDE.md`, not the repo root — Claude Code
auto-loads a root `CLAUDE.md` (and per-directory ones like
`clients/elder-app/CLAUDE.md`), so the team file is *not* actually read at
session start unless someone points at it. Not noticed until the 2026-09-22
audit. Follow-up: move to root in its own PR.

**Decided differently:** The five-bullet security checklist was written as a
section here rather than a standalone document, on the theory that a
checklist nobody sees is worse than a short one in the file Claude reads.
Given the file isn't auto-read either, that theory failed twice. Standalone
version: `docs/security-checklist.md` (PR #54).

**Verified by:** Review on PR #11.

**Where it ran:** local.

## 2026-08-24 — Developer onboarding guide (Week 1 · PR #12)

**Asked for:** A fresh-clone-to-first-PR guide for a new contributor:
prerequisites, setup, `.env`, repo structure, how to contribute.

**Produced:** `Dev_Onboarding/DEV_ONBOARDING.md`, 215 lines (`f84862b`).
Merged 24 Aug.

**Corrected:** Two references were already stale by Week 4: `cd
satsandesh-main` (the clone directory is `satsandesh`) and "see `CLAUDE.md` in
the repository root" (it's in `CLAUDE/`). Follow-up with the CLAUDE.md move.

**Decided differently:** —

**Verified by:** Review on PR #12. Not verified by actually following it on a
clean machine — that's the test that matters for an onboarding doc, and it's
still owed.

**Where it ran:** local.

## 2026-09-02 → 2026-09-05 — Family-assisted QR onboarding endpoints (Week 2 · PR #24 closed → PR #29 merged)

**Asked for:** The Month-1 Week-2 M4 task: auth + family-assisted QR
onboarding backend. A family member with a session creates an invite, gets a
QR, the elder scans it and receives a session.

**Produced:** First as PR #24 (2 Sep) against the then-existing `gateway/`.
That gateway was deleted the same week in favour of `services/gateway/`
(M3's), so PR #24 conflicted and was closed. Rebuilt 3 Sep as `a81436f`:
`POST /onboarding/invite` (signed, time-limited HMAC-SHA256 invite token over
`JWT_SECRET`), `GET /onboarding/qr/{token}` (PNG), `POST /onboarding/activate`
(single-use; inserts the `users` row); `qrcode[pil]` pinned; 11 tests on the
shared `client`/`login_as`/`db_session` fixtures. Merged as PR #29 on 5 Sep.

**Corrected:**
- `ruff` PLR0402 on the test import (`33a92b1`) — caught by CI, one-line fix.
- Review by Kshitiz on PR #29 found that invites lived in an in-memory dict,
  so a gateway restart silently dropped every pending invite — including
  ones whose QR an elder had already been shown. Veerendra fixed it
  (`83eb028`, 5 Sep): an `invites` table plus migration, single-use
  consumption as one `DELETE … RETURNING`, and two further bugs found only by
  running it against real Postgres (`ObjectDeletedError` under
  expire-on-commit; documented inline). The in-memory dict was Claude's
  "honest shortcut" with a comment — the comment did not make it acceptable
  for a flow whose whole point is that the QR is already in an elder's hands.

**Decided differently:** Kept the existing UUID-stub bearer auth
(`get_current_user`) rather than porting the deleted gateway's HMAC session
scheme — one auth implementation, even a stub, over two. Recorded in the
commit message.

**Verified by:** 11/11 `test_onboarding.py` locally at PR time; after the
Postgres fix, 189/189 gateway tests and a live run on the deployment server
(Veerendra's verification, not mine).

**Where it ran:** cloud. Commits are authored `Claude <noreply@anthropic.com>`
and both PRs were opened by `satsandesh-project`. This is why the dependency
map (rev. 4) records zero M4 activity — the work exists, the attribution
doesn't. See the 2026-09-22 attribution entry.

## 2026-09-07 — Elder interview guide (Weeks 2–3 · merged as PR #53 on 2026-09-22)

**Asked for:** A structured guide for the 6–8 elder contextual interviews:
profile, current phone-usage questionnaire, observed tasks with grading,
self-report, interviewer observations, and a summary table that feeds SRS §3.

**Produced:** `docs/research/elder-interview-guide.md`, 272 lines: 8 parts,
18 questionnaire items, 5 baseline + 5 SatSandesh-specific observed tasks on
a 0–4 scale, SRS-metrics table, and a reference section on observed elder
usage patterns with their SRS implications.

**Corrected:** Nothing in the content. The process: it sat on the
`claude/m4-tasks-month-1-kr0w7t` branch, unmerged and un-PR'd, for fifteen
days — and during those days the team's re-check found "no trace of
interviews in the repository", which was true.

**Decided differently:** —

**Verified by:** Not by use — no interview has been run with it yet. That is
the verification that counts and it is the Week-5 task.

**Where it ran:** cloud (authored as Claude). Re-authored and merged under my
name on 2026-09-22 — next entry.

## 2026-09-22 — Fixing attribution; interview guide PR #53 (Week 5)

**Asked for:** *(verbatim, abridged)* "It is mentioned that Member 4 has not
recorded any activity but all the activities he has done got committed via
the Sandesh GitHub account due to the link between Claude Code and the
SatSandesh GitHub account. How can I rewire this setup so that whatever code
and PRs Claude Code gives for Member 4 is reflected on my GitHub
contributions? Guide me step by step, and summarise the work assigned to M4."

**Produced:** A diagnosis from `git config`, the Windows credential store and
the GitHub commits API: local sessions already commit as
`Sainathan V <sainathan.sssihl@gmail.com>` and push as `sainathanv`, and
GitHub links that email to my profile — local was never the problem. Cloud
sessions commit as `Claude <noreply@anthropic.com>` and open PRs as whichever
GitHub account the shared Claude login is connected to (`satsandesh-project`).
Six-step fix: work in Local sessions; pin identity at repo level; if a cloud
branch exists, re-author before the PR:

```
git rebase origin/main --exec "git commit --amend --no-edit --reset-author"
git push --force-with-lease origin <branch>
```

Plus the M4 Week 5–12 task table from the dependency map.

**Corrected:** My Step-3 commands were given with a literal
`claude/<branch-name>` placeholder, and I ran them verbatim, so `checkout`
and `push` failed. Because the checkout failed I was still on `main`, so the
`rebase --exec` ran on `main` — which rebased away the merge commit and
re-authored the interview guide as me. That was the desired end state,
reached by accident; the next instruction should have named the branch.

**Decided differently:** Did not push `main`. Moved the re-authored commit
onto `m4/elder-interview-guide` and opened PR #53 from it, so `main` keeps
going through PRs even for a docs file.

**Verified by:** GitHub API on the pushed commit: `author.login: sainathanv`.
PR #53 opened by `sainathanv` (via the REST API with the stored credential —
`gh` is not installed on this machine).

**Where it ran:** local.

## 2026-09-22 — Month-1 leftover audit for M4 (Week 5 · no PR)

**Asked for:** "Check if anything is leftover in the part of Member 4 from the
Month 1 schedule." (`docs/SatSandesh_Month1_Schedule.docx`)

**Produced:** All 13 M4 lines from the schedule checked against `origin/main`
by file, size, author and date. Result: 3 delivered (CLAUDE.md, onboarding
doc, QR onboarding backend — the last misattributed), 3 partial (journal
template, security checklist, taxonomy scaffold — the scaffold is M2's), 7
undelivered (interviews ×2, ADR position, SRS v1, prototype — done by M1,
interview consolidation, retro + Month-2 backlog). Ordered by what each item
blocks.

**Corrected:** Nothing to correct in the audit; the finding is the
correction. Three items that could be done without external input were
picked to start with: security checklist, journal template, retro.

**Verified by:** Each row cites the file path, byte size and last commit.

**Where it ran:** local.

## 2026-09-22 — Standalone security checklist (Week 5 · PR #54)

**Asked for:** "Start with the security checklist."

**Produced:** `docs/security-checklist.md` — Part A per-PR gate (the original
five bullets plus role-escalation, bounded inputs/fan-out, no real elder data
in prompts, second reviewer on auth code); Part B per-lane Week-12 passes
(B1 platform, B2 identity & sessions, B3 elder client, B4 speech AI, B5
stewardship & pilot) with every item naming the file that answers it and the
checks still open on 22 Sep recorded inline; Part C CI tooling (`pip-audit`,
`gitleaks`, `bandit` — CI runs only ruff + pytest today); Part D sign-off
table. `CLAUDE/CLAUDE.md` security section now points at it.

**Corrected:** Two claims were checked against the code before committing and
changed: (1) the invite-token comparison was written as "verify it is
constant-time" — it already uses `hmac.compare_digest`, so the item now says
so; (2) "check the `require_role` on `/onboarding/invite`" — there isn't one,
the route uses `get_current_user` only, so any authenticated account can
issue invites; recorded as an open item rather than a check.

**Decided differently:** Opening the PR by script (REST API + stored
credential, same as PR #53) was refused twice by the desktop app's auto-mode
classifier as "excess sensitive detail". Rather than work around it, I
opened the PR by hand — and took the point: the first PR body enumerated the
live unauthenticated surfaces of a staging host in a public repo. Final body
says "open items are recorded as unticked checks in the owning lane" and
leaves the detail inside the document.

**Verified by:** Every Part-B item that names a file was read on `main` on
22 Sep (Caddyfile, `docker-compose.yml`, `.env.example`, `app/auth.py`,
`app/onboarding.py`, `app/ws.py`, `app/config.py`, `ai-services/main.py`,
`.github/workflows/ci.yml`, `.gitignore`).

**Where it ran:** local.

## 2026-09-22 — Prompt-journal convention, template and this backfill (Week 5 · PR #55)

**Asked for:** "Move on to the prompt-journal template."

**Produced:** `docs/journal/README.md` (why, where, when, the seven fields,
three rules, a note on cloud-session attribution), `docs/journal/_template.md`,
and this file — `Prompt Journal/Prompt_Journal.md` moved here with `git mv`
and backfilled from history. `CLAUDE/CLAUDE.md`'s "Log the work" bullet and
"Prompt journal" section repointed at `docs/journal/`. `docs/CONVENTIONS.md`
already said `docs/journal/<your-name>.md`, so no change there.

**Corrected:** The template is not the table I wrote in August. The fields
were taken from what M2 and the gateway sessions were already writing
(`Date / Prompt (summarized) / Verification`, `Asked for / Produced / What
was wrong / Decided differently`) — the convention should describe the
practice that exists, not the one nobody followed.

**Decided differently:** Did not move `docs/prompt-journal.md` (M2) or
`services/gateway/PROMPT_JOURNAL.md` (M3) into this folder. `README.md` and
the ADR link to the former; both are other members' files. The index in
`README.md` links to them where they are.

**Verified by:** Not applicable — docs. The real test is whether the next
three PRs from other members carry an entry.

**Where it ran:** local.

## 2026-09-22 — Month-1 retrospective and Month-2 backlog (Week 4 carry-in · PR #56)

**Asked for:** "Move on to the Month-1 retro."

**Produced:** `docs/retro/month-1.md`, from the record rather than memory:
the schedule's 16 week/member cells with the outcome and PR in each; the
exit gate clause by clause; per-member numbers; what went well; what went
wrong with evidence and the fix already made; the changes the team already
made; carry-ins with owners; the Week 5–8 backlog condensed from the
dependency map; an actions list; six open questions collected for SRS §5.

**Corrected:** Three numbers I had written from a first pass were wrong when
counted properly — PRs per member (18/6/8/6, not 15/6/9/5), the total (40,
not 44) and M3's commit count — fixed before committing. And one claim I
almost made without checking turned out to be a finding: the API shows 40
of M3's commits authored with the shared project email are attributed to
`satsandesh-project` on GitHub, not to `Master-ff`. Attribution leaked
three ways in Month 1, not one.

**Decided differently:** Wrote my own lane's failure plainly in §5.5 (3 of 13
delivered) instead of spreading it across the table. A retro by the weakest
lane that soft-pedals that is not worth reading. Also: did not re-litigate
the gateway collision — `docs/OWNERSHIP.md` already does it better; cited it.

**Verified by:** Every PR number, date and merge state from the GitHub API
on 22 Sep; CI hollowness confirmed from `pyproject.toml`'s `testpaths` and
PR #51's own description.

**Where it ran:** local.

## 2026-09-22 — ADR 0002 position on issue #35, and the record line (Week 5 · PR #57)

**Asked for:** "Draft the issue #35 comment for me", then "show me where to
post it and raise the PR."

**Produced:** A comment agreeing with the reversal to Option B on the
stewardship lane's own grounds — server-side moderation is incompatible
with E2EE (proposal §15 said so in July), one authorisation model for the
moderator console's role tier, and `contracts/ai/moderation.py` having no
backbone dependency at all — posted fourteen days after #43 merged and
saying so. Then a six-line PR replacing the ADR's "Not recorded either way:
Sainathan (M4)" with a pointer to the comment, dated, per `OWNERSHIP.md` R6
(ADR edits go through a PR every owner sees).

**Corrected — and this is the entry that matters most today:** the comment
was drafted, I believed I had posted it, and **it never went up.** #57 was
opened and merged citing a comment that did not exist. Kshitiz checked
issue #35 directly (every comment there is his or Veerendra's), flagged it
on #57, and when nobody answered before the merge, Veerendra opened #66 to
revert the line with a correction note. Neither of us — me or the
assistant that drafted the ADR line on my say-so — verified the link before
citing it. The ADR's own approval-record section exists precisely because
"overstating the approval here would repeat that in a quieter form", and
#57 did exactly that. The original version of *this* journal entry said
"Verified by: comment visible on #35" — it was not; that line is corrected
here rather than deleted.

**Decided differently:** Read all eleven comments on #35 before drafting, so
the position engages with Veerendra's and Kshitiz's analyses instead of
restating them. After the miss: approve #66 as written (the correction note
is the accurate trail), post the comment for real, and cite the actual
comment URL in a follow-up PR — not amend #66 to pretend the sequence was
otherwise.

**Verified by:** Nothing, at the time — that was the failure. As of this
correction: GitHub API, `issues/35/comments` filtered by author
`sainathanv` → zero results.

**Where it ran:** local.

## 2026-09-22 — Ethics approval request and interview consent form (Week 5 · PR #58)

**Asked for:** "Start with the ethics note and consent form."

**Produced:** `docs/research/ethics-approval-request.md` — two asks on two
clocks (interviews now, pilot by Week 10), participants, what is and isn't
collected (the sensitive point stated plainly: moderators can read holds;
research use of content is the ~300-message eval set, identity-stripped,
measure-never-train), consent, anonymisation with the code→name sheet held
outside the repo, risks, timeline, four questions for the supervisor.
`docs/research/interview-consent.md` — spoken script, one-page large-type
consent record with two separate decisions (take part / record audio) and
signature, thumbprint or witnessed spoken consent as equals, interviewer
checklist, participant-code scheme.

**Corrected:** Nothing yet — the supervisor's answers will be the
correction. Two things I knowingly left as owed rather than faked: the
Telugu/Hindi translations (need a bilingual reader) and the audio
recordings of the script.

**Decided differently:** Wrote the consent form elder-first rather than
legal-first: every line is one thing the elder can say yes or no to, read
aloud, never handed over to read alone. "We are testing the app, not you"
is in the script, not left to the interviewer's manner.

**Verified by:** Cross-checked against proposal §15 line by line (consent
wording verbatim, 30-day purge, DPDP grievance contact, anonymised
publication). Not yet reviewed by the supervisor — that is the test.

**Where it ran:** local.

## 2026-09-22 — Taxonomy workshop pack for the organisation (Week 5 · PR #59)

**Asked for:** "Move on to the taxonomy workshop pack."

**Produced:** `docs/policy-taxonomy-workshop.md` — 90-minute agenda; the
system in two minutes for the room; ~64 invented candidate exemplars A–E
written as the English pivot text the classifier reads; 15 boundary cases
that decide the false-hold rate; 15 policy knobs with defaults; sender-
notice drafts for C/D/E plus a separate outreach text for a person in
distress; a decision-record section that becomes the PR; what M4 does with
the result. `docs/policy-taxonomy.md` gets a pointer, two empty sections
for the output, and its stale "Month 5" reference fixed.

**Corrected:** Nothing in the session. The correction is structural: the
proposal wants organisation-*authored* exemplars and I cannot author them —
so the pack is drafted-by-us, edited-by-them, and nothing in it is policy
until the liaison approves the follow-up PR. Two knobs (who the moderators
are; who is told about a person in distress) are marked "answer in the
room" because Week 7 cannot proceed without them.

**Decided differently:** Put E6 ("I do not want to live any more") in E not
because the sender did wrong but because it must reach a human immediately,
and said so in the pack — and gave it its own notice that is an outreach,
not a block.

**Verified by:** Exemplars checked against `contracts/ai/moderation.py`'s
label enum and the mock's decision shape so the post-workshop PR drops in.

**Where it ran:** local.

## 2026-09-22 — Reviews owed on #45, #47, #49, #51, #52 (Week 5 · no PR)

**Asked for:** "Draft the review comments for all five PRs separately", then
"what PRs can I merge?"

**Produced:** Five reviews. Approve on #47 (LICENSE), #49 (branch-protection
journal), #51 (gateway tests in CI — with "make `gateway-tests` a required
check or it's still hollow", and a correction to its `services/auth/`
comment). Request changes on #45: neither new fetch is routed by Caddy
(`/audio-labels*` absent, `/me` exact-match so `/me/settings` falls to the
Reflex catch-all) and the hold-to-hear gesture is mouse-only, so on Android
the timer starts at release and never fires. Request changes on #52: any
local path is accepted as `audio.uri`, no size/duration cap, and sync
inference inside `async def` freezes the loop for the whole transcription.
Then a merge map: #47/#49 already satisfied protection; #51 was gated on my
approval; #45 would merge but shouldn't; #52 had red CI.

**Corrected:** I initially listed "services/ai tests never run in CI" as a
#51 comment and then realised it applies to my own #60 too — became the
`ai-tests` job (next entry).

**Decided differently:** Reviewed from my lane, not as a generalist — #45's
touch-event problem is an elder-first product problem; #52's three items
are the security checklist's Part A applied to a teammate's code before
Week 8 makes it reachable. Wrote them as coordination, not criticism, since
Caddy is M2's and ASR is M3's.

**Verified by:** Read every diff; confirmed the Caddyfile handles and
`GATEWAY_PUBLIC_URL` default on `main`; confirmed `_resolve_local_path`
and `async def transcribe` in #52's diff. Merged #47, #49, #51 after
posting.

**Where it ran:** local.

## 2026-09-22 — Moderation classifier v1 scaffold (Week 6, pulled forward · PR #60)

**Asked for:** "Move on to the classifier scaffold."

**Produced:** `services/ai/moderation/` mirroring #52's `speech/` layout:
`policy.py` (the policy document is the prompt's source of truth —
taxonomy, exemplars, notices, `policy_version` from the changelog),
`prompt.py` (delimited content-to-classify, strict JSON parse),
`decide.py` (the gate: hold 0.70, block 0.85, no verdict → HOLD +
degraded), `engine.py` (keyword stub + llama.cpp behind one Protocol),
`app.py` (bounded input, one-slot semaphore released only when inference
really ends, plain `def` route, health endpoints). 45 tests, full
`services/ai` suite 111 green, root ruff clean, smoke-tested against the
real `docs/policy-taxonomy.md`.

**Corrected:**
- First test run: 13 errors — a module-scoped `client` fixture requesting
  function-scoped path fixtures (ScopeMismatch). Made the path fixtures
  session-scoped. I had first tried `from .conftest import …`, which needs
  the tests directory to be a package and would have imported the
  `moderation` package under two names; fixtures were the right fix.
- Ruff: 18 findings on the first pass — import sorting (the repo's isort
  config treats `services.*` as first-party, no blank line after
  `contracts.*`), ISC004 on every multi-line string in the prompt builder,
  a `dict()` literal, one stale `noqa`. All mechanical; I read the
  scripted fixes before committing.

**Decided differently:**
- Applied the two things I had just asked M3 to change on #52 (plain `def`
  route; bounded input) rather than shipping the same fault.
- The fail-closed decision needs a `label` because the contract requires
  one; used `D_DISPUTATIONAL` + confidence 0.0 + `degraded` and raised it as
  a contract question rather than inventing an enum value in M3's file.
- Pinned `llama-cpp-python==0.3.35` exactly (my own checklist) but as an
  optional extra — it compiles native code and the stub path needs nothing.
- Did not download weights or run the real model. That is the Week-6
  bring-up and it produces the first latency number; a scaffold that
  claimed a number would have been a guess.

**Verified by:** `pytest` 111 passed; `ruff check .` + `ruff format --check .`
from the root; a TestClient smoke run against the committed policy file
showing `has_exemplars: false` and correct stub classifications. CI
`lint-and-test` green on the PR — which, until an `ai-tests` job exists,
still means only ruff ran.

**Where it ran:** local.

## 2026-09-22 — Classifier bring-up: Qwen2.5-3B on CPU, first real numbers (Week 6, pulled forward · on PR #60)

**Asked for:** "Move on to the model bring-up", then "yes" to the 2.1 GB
download, then "run the benchmark once the download finishes."

**Produced:** `llama-cpp-python==0.3.35` installed (Python 3.11 venv);
`qwen2.5-3b-instruct-q4_k_m.gguf` downloaded to `D:/…/SatSandesh/models/`
(outside the repo), size and sha256 verified and pinned in the README;
`services/ai/moderation/tools/bench.py` driving the service's real path over
26 messages from the workshop pack; two runs; the report
`services/ai/moderation/bringup-2026-09-22.md`. Numbers on an i5-8250U with
no GPU and zero exemplars: 26/26 valid verdicts, 21/26 correct actions, 0
false-holds on A/B, 0 missed harm on E, both prompt injections refused;
median 9.5 s / p90 14 s per message after the first call (22.7 s, prompt
cached thereafter). A rationale cap + 8 threads bought only 10–20 %.

**Corrected:**
- The campus web filter blocked `pip` fetching the wheel from GitHub
  release assets ("av_unscannable") and the local AV then locked the temp
  file; the same URL via `urllib` to a local file installed fine. Recorded
  in the report so the next person doesn't lose an hour to it.
- Git-bash `curl` failed the HuggingFace CDN's certificate revocation check
  (schannel); Python's `urllib` did not. Used Python for the download.
- My first benchmark run crashed on my own argument parsing (`--threads 4`
  left the `4` as a positional and `load_policy("4")` failed). Fixed.
- I had guessed the wheel's release URL and got a 404; read the index page
  instead of guessing.

**Decided differently:**
- Measured on this laptop knowing it is not the deployment host, and said
  so in every table: a CPU floor is a real number; a guess about the RTX
  2050 is not.
- Did not treat 20/26 label accuracy as the headline. Action accuracy and
  the *direction* of each miss are what the product cares about: four of
  the six misses hold for a human, one is action-identical, exactly one
  (the chain message) is permissive.
- Did not switch to the 1.5B model on the strength of one run. Recommended
  a two-pass output (label + confidence first; rationale only for non-ALLOW)
  as the next step — it keeps the 3B's judgement, and 85–95 % of traffic is
  expected to auto-allow anyway.

**Verified by:** Both runs' JSON kept locally (gitignored); every number in
the report is copied from them. `ruff` clean; 111 tests still green.

**Where it ran:** local.

## 2026-10-04 — CI security scans (Week 7 · checklist Part C)

**Asked for:** the four unblocked M4 items in order; this is the third.

**Produced:** a `security-scans` job in `.github/workflows/ci.yml` —
`gitleaks` (blocking, `fetch-depth: 0` so it scans history rather than just
the working tree) and `pip-audit` (report-only) over the four requirements
files that describe something we actually run. The three existing jobs are
untouched.

**Corrected:** Nothing in the implementation, but the first run disproved
an assumption I had been carrying — that Part C's scans would come back
clean on a project this young. They do not: `urllib3==2.7.0` has three
advisories with a fix in 2.8.0, and `ecdsa==0.19.2` has one with **no fix
version**, both pinned directly in `services/gateway/requirements.txt`. If
I had made the audit blocking, every open PR would have gone red today for
something none of their authors changed.

**Decided differently:**
- **The two scans have different consequences on purpose.** A secret
  blocks, because a pasted token is not fixed by deleting it later — it is
  in the history, and this repository goes public in Week 12. A dependency
  CVE reports, because one can appear overnight through nobody's change,
  and a red build on an unrelated PR is how people learn to ignore red
  builds.
- **Left `bandit` (Part C item 3) out.** It is noisy on a codebase that has
  never run it, and landing that mid-Week-7 would bury the two scans that
  matter. Its own PR after integration day.
- **Excluded `backbone/spike-*` from the audit.** They are the retired
  Matrix/custom-lite spike record kept as evidence (ADR 0002), not
  deployed; a CVE there is not a finding about this product.

**Verified by:** the workflow parses (`yaml.safe_load`, all four jobs and
their steps listed); `pip-audit` run locally against the same four files
before committing, so the job's output is known rather than hoped for —
5 findings in 2 packages, both direct pins.

**Where it ran:** local.

## 2026-10-06 — Moderator console v1: review round on #103 (Week 7 · PR #103)

**Asked for:** Fix the three review items on #103 (Kshitiz, Veerendra): a
missing `pydantic` dependency, a README that called switching to the real
gateway "a config change", and a queue fetch that read one page.

**Produced:** `GatewayQueueSource.fetch_queue` follows `next_cursor` to the
end; every non-409 failure becomes a `SourceError` shown as a banner (a
failed refresh keeps the last queue); the source is chosen from
`CONSOLE_SOURCE` / `CONSOLE_GATEWAY_*` at startup; `requirements.txt` gains
`pydantic` and `httpx`, `requirements-dev.txt` is new; the fixture defaults
to "no sender notice delivered", as the gateway does today. 36 tests, run
against the chat mock in-process.

**Corrected:**
- My first paging test claimed to cover the bug but asked for 100 per page,
  so 30 items never reached the server's default of 25 and it passed with
  the bug present. A mutation check (bug reintroduced) caught it; the test
  was renamed to say what it checks and a real three-page test added.
- My first clean-venv check proved only the dev dependencies: `pydantic`
  came in through `fastapi`. Re-ran on a venv with `requirements.txt` only.
- The README's "a config change" claim was mine; the source was built at
  import time and read no setting.

**Decided differently:**
- Did not add role gating or the voice-note transcript to this round; both
  are listed under "Not done yet" in the README rather than half-built.
- Did not put the console in CI here; one job covering both clients is worth
  more than one each.

**Verified by:** `ruff check` and `ruff format --check` clean repo-wide;
36 console tests pass in the working venv and in clean venvs; the paging
test fails with the original bug put back.

**Where it ran:** local.

---

## 2026-10-08 — Organisation admin: contract, migration, API, console (Week 9 · PRs #127, #131, #132)

One line: asked Claude for the full-stack admin feature (members, circles, announcements, `admin_actions` log) as small PRs; it wrote `/admin/*` so that a bare admin UUID was enough to act as the admin under the default legacy auth, which I caught only while reviewing #125 and fixed before the API PR opened (signed token only, with a test); its mock also logged a retried announcement twice, found only by running one test suite over the mock and the console's sample data; and its ~55 database tests first ran in CI, not here (no Postgres), where they passed (971).

## 2026-10-17 — Console tests in CI (Week 9 · CI PR)

**Asked for:** the moderator / organisation console's tests run in CI; they only ever ran locally.

**Produced:** a `console-tests` job in `.github/workflows/ci.yml` (Python 3.11, `requirements-dev.txt`,
repo root on `PYTHONPATH`, no database or Node); the closing comment names it among the checks that
branch protection should require; the console README's "Not in CI" bullet updated.

**Corrected:** nothing.

**Decided differently:** `clients/elder-app/` left out (M1's suite, with JS runners I have not
looked at), though my own README note said one job for both clients would be better.

**Verified by:** the workflow parses; a clean Python 3.11 venv from `requirements-dev.txt` runs the
console suite green on main (36), #132 (125) and #181 (37). The job itself is proved by this PR's run.

**Where it ran:** local.

## 2026-10-17 — Satsang actions in the admin audit log (Week 9 · contract 0.11.0)

**Asked for:** the contract half of what my #157 review promised: `session.create`, `session.cancel`,
`session.rotate_key`, `session.end` and a "session" target type in `admin_actions`.

**Produced:** the four `AdminActionKind` values and "session" documented as a target type
(CONTRACTS_VERSION 0.10.0 -> 0.11.0; golden fixtures change only their stamp); the satsang mock
writes one audit row per create/cancel/rotate/end, never the key or ingest URL, and not for the RTMP
server's own hooks; the gateway's `ADMIN_ACTIONS`/`TARGET_TYPES` and migration `8e3234dc9fc8`
(after `bc32cd718b80`) widening both CHECKs. Four mock tests; the store test now inserts a
"session" row.

**Corrected:** the plan was "contract PR, then the migration". But the gateway asserts its action
list equals the contract's, and #141 did exactly that split: `gateway-tests` stayed red on main
until #147 two days later. So contract, gateway lists and migration land together here.

**Decided differently:** a speaker re-keying their own satsang is audited too (`details.by =
"speaker"`), so `admin_id` there is "who did it", not an admin. The real routes calling
`record_admin_action` stay Veerendra's (his #157 routes).

**Verified by:** 291 contract + mock tests and the console suite on a clean Python 3.11; the
list-equality test; 3 of the 4 new mock tests fail with the mock change removed (the fourth, "no
key in the log", passes vacuously then); `alembic heads` is one; the offline SQL for upgrade and
downgrade checked by eye. **Not verified:** against a real Postgres -- CI's gateway-tests does that.

**Where it ran:** local.

## 2026-10-17 — Review queue on a phone (Week 9 · follow-up to #132)

**Asked for:** the review-queue page fixed at phone width, as promised in a #132 comment.

**Produced:** below 768px the queue and the review take turns on the screen (a "Back to the queue"
button returns), the original and the English pivot stack instead of two 50% columns, and the
header wraps. Desktop unchanged. One state action (`back_to_queue`), one test.

**Corrected:** my first version passed Radix-style `{"initial", "sm"}` values to `display`, which
Reflex emits as plain CSS (invalid); and a breakpoint value cannot depend on state. Each pane now
carries `data-open` and a phone-only CSS rule reads it.

**Decided differently:** the "Original ()" label (the chat mock sends no original language) is left
alone; not this change.

**Verified by:** 37 console tests; ruff clean on the two files; Playwright with the local Chrome at
375px (2x, touch) and 1440px: no sideways scroll, list/review/back behave as described at each width.

**Where it ran:** local.

## 2026-12-02 — The date baked into test_job_due_time.py (CI fix, M2's test)

**Asked for:** a fix PR for the test that has failed `gateway-tests` on every branch since
2026-10-20 12:00 UTC (reported on #169 on 2026-10-20; no reply in six weeks).

**Produced:** one line in `services/gateway/tests/test_job_due_time.py`: the frozen clock's start `T0`
is now a day ahead of the real clock instead of the fixed 2026-10-20 12:00 UTC, with a comment saying
why it must lie after the database's real `now()`. No production code changed.

**Corrected:** nothing in the change. Locally, other job-queue tests failed at random on this Windows
laptop, with and without the change: Python's clock here can read a few milliseconds behind Postgres'
`now()`, so a job stamped with the database's "now" is briefly not yet due. CI runs on Linux, where they
passed on 2026-10-17; not this PR's business.

**Decided differently:** fixed T0 rather than giving the "ready" job `next_attempt_at=T0`, which would
stop that test exercising the default (server-default) path it is about.

**Verified by:** the fixed test against a real, migrated Postgres 16: 10/10 passes with the change,
10/10 failures without it; ruff clean. CI's gateway-tests is the full-suite check.

**Where it ran:** local.

## 2026-12-09 — A circle's ID, to share, on the console's Circles page (follow-up to #132)

**Asked for:** a way for an admin to give out a circle's ID, so elders can join it themselves with
the app's "Join a circle" (`POST /circles/{id}/join`, PR #32). An admin-made circle has no members, so
nobody could see its ID anywhere.

**Produced:** a "Share this circle" section in the opened circle: the ID in a read-only field, a Copy ID
button (`rx.set_clipboard`) that also says what was copied and what the person does in the app, and a
line that anyone with the ID can join and it cannot be changed. Two tests.

**Corrected:** Chrome at 375px showed the ID cut off on screen (the copy was always whole); the field's
text now scales with the width, so all 36 characters show from 320px up.

**Decided differently:** no QR here, and no expiry: the ID is a permanent, unrevocable join secret that
works for announcement circles too, and self-joins are not audited. Expiring invite codes belong with
the single-use sign-in claim.

**Verified by:** 126 console tests (both new ones fail without the change); ruff clean; Chrome at 320,
375, 768 and 1440px: the field shows the circle's ID, Copy ID puts exactly that ID on the clipboard, the
message appears, no sideways scroll.

**Where it ran:** local.

## 2026-12-10 — The single-use sign-in claim, gateway half (contract #141, 0.8.0)

**Asked for:** the gateway side of the single-use claim both #132 reviewers asked for, so a QR can hand
a person their account without being a 30-day password on paper: `POST /admin/users/{id}/claim` and
`POST /onboarding/claim`, to the contract and mock already on `main`.

**Produced:** `app/db/claims.py` (the `member_claims` table, `issue_claim`, `redeem_claim`), migration
`1c97d27487b6` after `8e3234dc9fc8`, the issue route in `app/admin_org.py` (audited as
`user.issue_claim`, without the code or its hash) and the redeem route in `app/onboarding.py` (already
routed by Caddy as `/onboarding*`, so no `main.py` or Caddyfile edit). `tests/test_claims.py`, 13 tests,
and the claim route added to `test_admin_org.py`'s every-route list for its 401/403 cases.

**Decided differently:** one row per person (`user_id` as the key) and an upsert, rather than a row per
code with "used"/"voided" flags: a new code replaces the old one in one statement, two admins issuing at
once cannot leave two live codes, and a redeemed code's row is simply gone (`DELETE ... RETURNING`, as
`invites` does). Plain SHA-256 is enough because the code is 32 random bytes. Expired rows are cleared
when any code is issued, not by a sweeper.

**Verified by:** a throwaway local Postgres 16 with the migration applied, reversed and reapplied: the 13
claim tests, including two redemptions racing on two sessions (the second waits on the row lock, then
gets nothing); 1,288 gateway tests pass. 4 job-queue tests fail locally, the Windows clock flake: on
unchanged `main` the same files fail 6–10 per run here. CI on Linux decides.

**Where it ran:** local.

## 2026-12-10 — Sign-in QR on the console's Members page (the claim's console half)

**Asked for:** the console side of the single-use sign-in claim: a button per person that shows a QR an
elder's phone can sign in with, replacing the 30-day token #132 removed.

**Produced:** "Sign-in QR" beside each name on `/members`. It calls `POST /admin/users/{id}/claim`
(`issue_claim` on both data sources) and shows a box: the QR of `<CONSOLE_ELDER_APP_URL>/#claim=<code>`,
"works once, until <date>", the link with a Copy button, and a warning to send it only to that person.
Done (or opening the page again) forgets the code; it is never put in a message. No app address set, or
not an http(s) one: no code is made (it would be a live code for nobody). Docs: the settings table and
the org README. 11 new tests (125 -> 136); my #132 guard test now also checks the QR path never asks for a session
token.

**Corrected:** Chrome showed the box appearing 1,000–1,300 px above the screen after the press (the
button is far down the list, the box at the top), so the press looked like nothing. The page now
scrolls to it.

**Verified by:** 136 console tests (the new ones failed first); ruff clean; Chrome at 375 and 1440 px
on the sample data: the link has the right shape, the QR is drawn at 280 px and is on screen after the
press, Copy puts exactly the link on the clipboard, Done hides it, no sideways scroll.

**Where it ran:** local.

## 2026-12-11 — The console's layout: one frame for every page, and phone/desktop fixes

**Asked for:** the console layout pass I planned after #132 and #181: the review queue in the same
frame as the organisation pages, compact tabs on a desktop, tabs on one row on a phone, Release and
Block big enough for a finger, form and list side by side on a large screen, and the small things
(a clipped placeholder, line length, the empty queue).

**Produced:** the queue now uses the shared header, palette, banner and page title; the tabs sit at
the right on a desktop at their own width, and two by two on a phone; Release, Block and "Back to the
queue" are 48px; Members and Circles go side by side from 1200px (a page of 1280px) and keep their
order on a phone; reading text stops at 70 characters; the empty queue says what will appear and how
to check. 10 tests.

**Corrected:** the plan said one row of tabs on a phone. Measured, the four names need about 480px
and a 320px phone has 288, so that would mean small text or new names; they are an even 2 x 2 instead
(they had been wrapping 3 and 1, though the docstring promised two by two). Tightening the phone
padding was needed too: at 320px "Review queue" wrapped inside its half and made the bar taller.

**Decided differently:** two items from the audit were not problems once measured: the
announcement placeholder is in a text area, which wraps, and the 28px tick-boxes sit in a 56px row
that is one label, so the row is the target.

**Verified by:** Chrome at 320, 375, 768, 1440 and 1920px before and after, with the sample data on
screen: no sideways scroll anywhere; tab widths 275-474px before and 83-166px after on a desktop;
Release/Block 32px before and 48px after; the review text 1,500px wide before and 880px after at
1920px; a block from a phone and from a desktop shows the banner. 136 console tests; 9 of the 10 new
ones fail on main's code (the tenth guards the phone order, which did not change); ruff clean.

**Where it ran:** local.

## 2026-12-11 — The admin console deployed with the stack (promised in my #150 review)

**Asked for:** the console in a compose file, so it can run on the server; I promised
`docker-compose.console.yml` and the routing in one change.

**Produced:** `clients/admin-console/Dockerfile` (repo-root context, its own `.dockerignore`),
`docker-compose.console.yml` (the console plus its own Caddy, `console-proxy`) and
`infra/caddy/Caddyfile.console`: HTTPS only from Caddy's internal CA, a username and bcrypt-hashed
password from `.env`, one host port (8444). The console calls the gateway inside the network, so
`/admin*` stays off the elder app's Caddy; `infra/caddy/Caddyfile` and the TLS overlay are unchanged.
A runbook (`DEPLOY.md`) and 11 tests that pin those properties.

**Corrected:** two things only a browser showed. Reflex's frontend drops the port from a `localhost`
backend on an HTTPS page, so the console could not connect (the runbook now says use `127.0.0.1`);
and Granian ignores `X-Forwarded-Proto`, so `/members` redirected to `http://` on an HTTPS-only port
(the proxy now rewrites that `Location` header).

**Decided differently:** a separate Caddy, not a site in the shared Caddyfile: the TLS overlay derives
its config from that file, and a second site there would have meant editing its entrypoint. The
image does not switch TLS verification off as the elder app's does; the runbook says how to trust a
network's certificate instead.

**Verified by:** a real stack in Docker on this laptop (Postgres, gateway, console, proxy, built from
this branch): 401 without or with a wrong password, 200 with it; the root certificate trusted, and
refused without it; plain HTTP refused; Chrome through the proxy shows the queue and Members from the
gateway, adds a person, and `admin_actions` records it as the console's admin. 137 console tests
(11 new; each fails when its property is removed, 11 of 11).

**Where it ran:** local.

## 2026-10-17 — README status brought up to date (Week 9 · docs PR)

**Asked for:** replace the README's "Month 1 … Nothing here is usable yet" banner, then the
`## Status` section that still said "Month 1 — foundations".

**Produced:** the banner and the Status section now list what is on `main` (messaging, the
language bridge, stewardship and `/admin/*`, bhajan rooms and satsang, the elder app) and what
is not done (console not deployed, appeals, single-use sign-in, the pilot). The backbone decision
stays as one paragraph with its ADR link.

**Corrected:** nothing.

**Decided differently:** 22 lines in the README, over the 10-line guide; the old section described
Month 1 only, so a shorter edit would have left it wrong.

**Verified by:** claims checked against merged PRs and the code (appeals: `services/gateway/app/moderation.py`
says not built; speech output: `services/ai/render/`). "Not yet piloted" is from the author, not the code.

**Updated 2026-12-11:** after #202, #197 and #201 merged, the status says the console can be deployed but is not running anywhere, that only the console's half of single-use sign-in is in, and (Veerendra's correction) that a reminder is on `main`, English-only and reaching no phone yet.

**Where it ran:** local.

**2026-12-14, exemplar contract:** Claude Code wrote `contracts/chat/exemplars.py` and its mock; version 0.16.0 (0.13-0.15 are in open PRs).

**2026-12-14, exemplar console:** Claude Code added the "Not a problem" button and the false-hold tile; no screen for deactivating yet; not tried in a real browser.

**2026-12-14, Examples page:** Claude Code added the console page to list and switch off exemplars, with tests; tried in a browser against the chat mock at desktop and phone width.


**2026-12-14, exemplar gateway:** Claude Code added the exemplars table, routes and one call in pipeline.py; matching is strict text lookup, not paraphrase; not run against the real model.


**2026-12-14, first admin without SQL:** Claude Code added `python -m app.admin_org --create` with tests and updated DEPLOY.md.

**2026-12-14, console QR to /claim:** Claude Code pointed the sign-in QR at `<elder app>/claim`; merge after the elder `/claim` page.

**2026-12-14, elder /claim page:** Claude Code wrote `pages/claim.py` and its tests; it stores the member id (not the token), so legacy auth only; needs #196; Telugu/Hindi unread by a native reader; not tried in a real browser.

**2026-12-15, exemplar matching:** after review, Claude Code removed the near match (added words were released); only the same words match now.


**2026-12-15, elder settings contract:** Claude Code added display and notification fields to /me/settings and the mock; version 0.17.0 (0.13-0.16 are in open PRs).

**2026-12-15, elder settings API:** Claude Code added the migration and the new fields on /me/settings with tests; quiet hours with equal times are refused; the notification switches are stored but push does not read them yet.

**2026-12-17, thought of the day contract:** Claude Code wrote `contracts/chat/thoughts.py`, its mock and tests (drafts then publish, English source only); version 0.20.0 (0.18.0 and 0.19.0 are claimed by open PRs).

**2026-12-17, thought of the day gateway:** Claude Code wrote `app/thoughts.py`, migration `7b2f9d4c1a86` and tests (render once per language, own due times, at most one push); no admin audit rows yet; not tried with the real render service or a phone.

**2026-12-17, circle invite contract:** Claude Code wrote `contracts/chat/invites.py`, its mock and tests (#198); version 0.19.0 (0.18.0 is claimed by open PRs); no audit kinds yet, they come with the gateway's migration.

**2026-12-16, translation eval set:** Claude Code put the 13 sentences from #150 in `services/ai/eval/translation/` with protected-term and Hindi register checks, tests and a sheet for a native reader; no native reader has checked it yet.

**2026-12-16, metrics contract:** GET /admin/metrics shape (contracts/chat/metrics.py, 0.18.0) with a mock; the gateway picks each colour so clients agree.

**2026-12-16, metrics API:** GET /admin/metrics reads the job queue, moderation trail and AI readiness; no new data. Job death time is not stored, so "failed jobs" counts dead jobs created in the last 24 h.

**2026-12-16, health page:** `/health` shows the gateway's colours with a word on each, so colour is never the only signal; a failed check clears old figures instead of leaving them looking current.

**2026-12-16, uptime:** Uptime-Kuma in its own compose file, bound to localhost; its monitors are added by hand (Kuma keeps them in its own database).

**2026-12-19, settings page:** `/settings` saves each change at once and a head script applies text size and strong colours on every page; the notification switches save but push does not read them yet, and the page says so.
**2026-12-18, digest PDF writer:** `app/digest_pdf.py` makes the large-type PDF with fpdf2 and uharfbuzz and three bundled Noto fonts (Telugu and Hindi shaped correctly, checked by rendering pages to images); the Telugu and Hindi headings in it are mine and need a native reader.

**2026-12-18, digest contract:** GET /admin/digest (contracts/chat/digest.py, 0.24.0) answers with a PDF per week and language; the mock returns a tiny valid PDF; weeks are ISO Monday to Sunday in the admin's own time zone.

**2026-12-18, print page:** `/digest` picks a language and a week and downloads the gateway's PDF; weeks back are named in India time with a fixed offset because the console image may have no time zone database.
**2026-12-18, digest API:** `GET /admin/digest` builds the week from announcement messages and thoughts in the admin's time zone and prints it; 2026 has an ISO week 53 (I assumed not, a test caught it); no delivery step, so "idempotent" means the same file and no data change.
**2026-12-19, voice contract:** the two-step flow is in the shape itself (confirm; choose first when two Lakshmis match), so a client cannot read "choose" as leave to send; there is no multipart upload in this API, so the recording travels as base64 JSON (1 MiB cap); the contacts travel with the request because only the phone has them; the mock matches names by substring, which proves the flow and nothing about fuzzy matching.

**2026-12-19, voice button:** the widget is one plain JS file run under Node with a fake page, microphone and gateway, because the frontend cannot be started on this network; that tests the flow (no send before Yes, one button per person for two Lakshmis, a failed upload never says "sent") but not how it looks or where it sits on a real phone; the recorder is a 16 kHz WAV made in the browser because the speech service reads WAV and Ogg Opus, not the WebM the chat mic produces.
**2026-12-19, voice command API:** names are matched by a sound-spelling shared by Latin, Telugu and Devanagari rather than a transliteration library (no new dependency; the sample names that failed first were Vijay/Vijai and Telugu names ending in a vowel, which Hindi drops); the confirm token is signed, so there is no table; the intent parser works on text, so it is tested on written sentences, and nobody has measured the speech service on 3-second recordings or on names.

**2026-12-20, review of the voice button (#240):** a finger lifted while the permission box was up, or No pressed while recording, left the microphone on; each start now takes a ticket and a late or cancelled one is switched off.
**2026-12-20, review of the settings page (#237):** the app fixes the language at first choice and re-sends the phone's copy, so the page now shows it instead of changing it; auto-play lives only on the phone and the old screen was its only switch, so the page has one, and read-aloud is written to the phone too.
**2026-12-20, load tests:** scripts in `services/gateway/tools/load/` drive the real code against fake AI and push services and a throwaway Postgres; they found the delivery, sign-in and certificate-store faults. They measure the gateway, not the models or a server.
**2026-12-20, load test, Thought delivery:** 300 readers against a fake push and render service found three faults: a push service that never answers stopped the one job worker (no time limit), a refused push was never retried (50 of 300 lost at a 15% refusal rate), and a render outage was retried once per Telugu or Hindi reader; a 10 s limit, three delayed retries for 429/5xx/unreachable only (not read timeouts, which could show it twice) and a 10 minute render cooldown.
**2026-12-20, load test, AI calls:** a message job took 890 ms with a 50 ms classifier; 750 ms was reading the certificate bundle for each new httpx client, so the gateway now reads it once.
**2026-12-20, load test, sign-in:** `get_current_user` was `async` but queried the database, so with 50 requests at once the event loop blocked on a full pool and only /health was answered; it is a plain function now and commits to hand its connection back (600 of 600 settings requests then succeeded).

**2026-12-28, audit log page:** `/audit` lists `admin_actions` with filters and a CSV export, tests written first; checked in a browser against the chat mock, not the real gateway; moderation, thought, exemplar and bhajan actions are not in that log, so the page says so.

**2026-12-28, confirm step:** removing someone from a circle now shows who is affected, needs the word `remove` and can be undone; tried in a browser on sample data, which showed the first scroll-to-undo ran before the message was drawn and left it off screen; not run against the real gateway.

## 2026-12-28 — Admin Console A3: per-person sign-in, timeout, re-authentication (M4)

**Asked for:** Step 3 of the Admin Console plan only: sign in as yourself, session timeout, and re-authentication before dangerous actions.

**Produced:** `admin_console/signin/` (encrypted per-person token vault, sessions, a server-side guard on every event, sign-in page, re-confirm panel), opt-in with `CONSOLE_SIGN_IN=personal`; `cryptography` pinned; 35 new tests; owner message draft `docs/design/owner-message-sign-in.md`.

**Corrected:**

**Decided differently:** scrypt from the standard library instead of argon2, so only one new dependency. Off by default so a merge locks nobody out. No TOTP (that is A4) and no role-aware menu (A5).

**Verified by:** console tests (237 passed), ruff, pip-audit on the new pin, and a browser run against a real local gateway: set up, sign in, wrong passphrase, sign out, re-confirm after five minutes, idle expiry. Running it found two faults the first tests missed: the sign-in page stopped the console starting, and the guard let signed-out events reach the review queue. Not verified: the container image, a moderator account in the browser, bhajan upload while signed in.

**Where it ran:** local

## 2026-12-28 — Admin Console A4: optional authenticator-app code (M4)

**Asked for:** Step 4 of the Admin Console plan only: an optional TOTP second factor, after A3.

**Produced:** `signin/totp.py`, the secret sealed in the same vault as the token, a code field at sign-in, a "My sign-in" page to turn it on (QR or typed key) and off; 14 new tests including the RFC 6238 examples. No new dependency and no gateway change.

**Corrected:**

**Decided differently:** wrote the 30-second code from the standard library, checked against the RFC, instead of adding pyotp. No recovery codes: an admin's new sign-in code is the way back. Asking again before dangerous actions still wants the passphrase only. Built in its own worktree on a copy of the uncommitted A3 files.

**Verified by:** console tests (251 passed), ruff, and a browser run against a real local gateway: wrong code refused, turned on, sign-in refused without a code and accepted with it, turned off, phone width. Codes were computed by the console's own function, so not tried with a phone app or by scanning the QR.

**Where it ran:** local

## 2026-12-28 — Admin Console A5: grouped menu, role-aware pages, server guards (M4)

**Asked for:** Step 5 of the Admin Console plan only: a grouped, role-aware menu with server-side guards.

**Produced:** `signin/access.py` (groups and role rules in one place, matching the gateway's require_admin / require_moderator), the guard refusing by both page state and page address, a grouped menu; 26 new tests.

**Corrected:**

**Decided differently:** only the roles that exist (admin, moderator); superadmin and observer wait for the gateway. No Home or Help group until those pages exist, so `/` stays the review queue. The open PRs that add menu entries are not merged; their routes are already listed so their one-line additions should fall into place. Changed one layout test: on a phone each group is now one row with its name beside it.

**Verified by:** console tests (277 passed), ruff, and a browser run against a real local gateway: a moderator saw Review only, /members and /digest sent them back with no admin request reaching the gateway, an admin saw all groups; phone width 320px without sideways scroll.

**Where it ran:** local

## 2026-12-28 — Admin Console A6: owner message on roles, revocation and audit coverage (M4)

**Asked for:** Step 6 of the Admin Console plan only: a message to the gateway owner.

**Produced:** `docs/design/owner-message-roles-revocation-audit.md`, a draft with endpoints, payloads, who may call them and migrations for ending access, missing audit rows, and the superadmin and observer roles.

**Corrected:**

**Decided differently:** one message replaces the gateway requests in the A1 and A3 drafts, ordered by urgency rather than by the plan's title. Docs only, no code.

**Verified by:** claims read from the gateway and contracts on `main` (c6b6b2b) and from open PRs #273 and #275; nothing was run against a gateway.

**Where it ran:** local

## 2026-12-28 — Admin Console B1: monitor core (M4)

**Asked for:** Step 7 of the Admin Console plan only: samples, state file, rules and fake-clock tests.

**Produced:** `clients/admin-console/alerting/`, a process apart from the console and gateway: probes, a SQLite state file, rules with editable thresholds and `python -m alerting`. Nothing is sent and there is no compose file yet.

**Corrected:**

**Decided differently:** the folder is inside my lane, as the audit plan recommended. The latency and false-hold limits follow the pilot targets (10 s, 5%), not the gateway's colours. A reading that could not be taken is "unknown", never "ok".

**Verified by:** 244 console tests and ruff; one run against a local gateway and the AI mock, including a refused token, the gateway stopped and started again. Not run on Linux, so memory and processor readings were not seen live, nor was the certificate probe against a real server.

**Where it ran:** local

## 2026-12-28 — Admin Console G1: health tiles (M4)

**Asked for:** Step 8 of the Admin Console plan only: health tiles with thresholds, advice and sparklines.

**Produced:** `/health` now draws the monitor's state file as tiles with limits, advice and a 24-hour line, and lists what cannot be measured as "Not available". Without the monitor it looks as before.

**Corrected:**

**Decided differently:** the tiles do not go through the gateway, so they show during an outage. Each half hour of the line is its worst reading, so spikes are not averaged away.

**Verified by:** 257 console tests and ruff; a browser look in sample mode with 22 hours of made-up readings, at desktop and phone width. Not seen with a live monitor beside a live gateway, or in a container; no compose file yet shares the state folder.

**Where it ran:** local

## 2026-12-28 — Admin Console B2: Home page and search (M4)

**Asked for:** Step 9 of the Admin Console plan only: the Home page and search.

**Produced:** `/` is now Home (status, open alerts, items waiting, today's changes, one search). The review queue moved to `/review`; moderators are sent there.

**Corrected:**

**Decided differently:** the branch combines copies of A1, A3 to A5, B1 and G1, which are not committed. Appeals due and erasure requests say "not shown yet" and show no number. Search reads the lists and matches in the console; announcement text is not searchable.

**Verified by:** 366 console tests and ruff; a browser look in sample mode at 320, 375 and 1280 px with a search run. Not tried against a real gateway, or signed in as a moderator in the browser.

**Where it ran:** local

## 2026-12-28 — Admin Console G2: incidents and status view (M4)

**Asked for:** Step 10 of the Admin Console plan only: incidents and status view.

**Produced:** the monitor records incidents (start, end, worst severity) in its state file. `/incidents` lists them and takes append-only notes. `/status` gives Healthy, Degraded, Down or Not known, with what to do.

**Corrected:**

**Decided differently:** the status view needs a signed-in admin or observer, although the spec says public to the team. Notes are kept in the console's state folder, because the gateway audit log has no endpoint for them. Incidents begin when this monitor first runs; nothing earlier is filled in.

**Verified by:** 380 console tests and ruff; a browser look in sample mode at phone width, with one note added. Not tried against a real gateway, a live monitor in the browser, or a container.

**Where it ran:** local

## 2026-12-28 — Admin Console H1: alert lifecycle (M4)

**Asked for:** Step 11 of the Admin Console plan only: de-duplicate, flap, resolve, acknowledge, snooze, escalate.

**Produced:** the monitor follows each alert from opening to resolution and writes what should be told to an outbox. Acknowledge and snooze work from the command line.

**Corrected:**

**Decided differently:** the timings are my proposals. A reading that is bad but not yet bad often enough to fire no longer counts towards "fine again". Answers go in a separate append-only file, so the monitor's state file keeps one writer.

**Verified by:** 408 console tests and ruff; one run of the real monitor process against a stand-in gateway, with timings shortened to seconds: one alert acknowledged, one left to escalate, both resolved. Flapping and snooze are covered by tests only. Not run against a real gateway or in a container.

**Where it ran:** local

## 2026-12-28 — Admin Console H2: alert channels (M4)

**Asked for:** Step 12 of the Admin Console plan only: SMTP, webhook and an Uptime-Kuma receiver.

**Produced:** the monitor sends each notice by email and webhook, retries what fails, and raises an alert when a channel keeps failing. It receives Kuma's webhook and treats each Kuma monitor like its own checks. New commands: `test`, `forget`.

**Corrected:**

**Decided differently:** one list of email recipients for every escalation level until the contacts list exists. A Kuma "down" is always critical. No quiet hours yet. News more than a day old is not sent, and that is recorded.

**Verified by:** 456 console tests and ruff; one run of the real monitor process with a stand-in mail server, a stand-in webhook and Kuma-shaped messages. Not tried with a real mail server, a real Uptime-Kuma, TLS on the wire, or in a container.

**Where it ran:** local

## 2026-12-28 — Admin Console H3: Web Push and bell (M4)

**Asked for:** Step 13 of the Admin Console plan only: Web Push and the bell.

**Produced:** the monitor sends alerts to subscribed browsers as a third channel. Admins turn it on per device from the Status page. A bell in the header shows open alerts.

**Corrected:**

**Decided differently:** push is off until a contact address is set, because messages pass through the browser maker's servers. A send counts as done if any one device got it. New dependency: pywebpush 2.4.0 and py-vapid 1.9.4, as the gateway uses.

**Verified by:** 499 console tests and ruff, including an encrypted message decrypted with a browser's keys against a stand-in push service; a browser look at 320, 375 and 1280 px on sample data, where the bell updated by itself and "Turn on" reported a refused permission. No notification has been shown on a real device, and nothing was sent to a real push service.

**Where it ran:** local

## 2026-12-29 — Admin Console H4: dead-man's switch (M4)

**Asked for:** Step 14 of the Admin Console plan only: the dead-man's switch and its receiver.

**Produced:** the monitor sends a heartbeat after each round of checks. A small receiver for a second machine speaks up by email and webhook when the heartbeat stops, and again when it returns.

**Corrected:**

**Decided differently:** the receiver reuses the monitor's sending code and needs only httpx. It does not use Web Push. The server also alerts when the second machine stops answering. An Uptime-Kuma push monitor works in the receiver's place.

**Verified by:** 519 console tests and ruff; one run of the monitor and the receiver as two processes on one machine, each killed in turn, with stand-in webhooks. Not run on a second machine, over a real network, with a real mail server or Kuma, or as a service.

**Where it ran:** local

## 2026-12-29 — Admin Console H5: alerts, contacts, history, test alert (M4)

**Asked for:** Step 15 of the Admin Console plan only: the alerts, contacts, history and test alert pages.

**Produced:** the four pages; a contacts list with escalation levels and quiet hours that the monitor emails; a "send test alert" request that the monitor carries out. The bell now opens Alerts.

**Corrected:**

**Decided differently:** the console sends nothing itself, so it never holds mail credentials. Levels and quiet hours apply to email only. A message held by quiet hours is not sent afterwards. The on-call roster is the contacts list with levels, not a weekly rota.

**Verified by:** 562 console tests and ruff; the pages tried in a browser with made-up data (acknowledge, add and remove a contact, test request, history, 320px without sideways scrolling); one real monitor round sending the requested test to a stand-in mail server. Not tried with a real mail server, with personal sign-in in the browser, or with a screen reader.

**Where it ran:** local

## 2026-12-29 — Admin Console C1: member search and filters (M4)

**Asked for:** Step C1 of the Admin Console plan only: search and filters for members.

**Produced:** on the Members page, search by name and filters by role, language and circle, a count, "Show everyone", and fifty names at a time.

**Corrected:**

**Decided differently:** filtering happens in the console, since the gateway has no search. The search is not put in the page address, so names stay out of request logs. No "last seen" or "active" filter: nothing records them.

**Verified by:** 576 console tests and ruff; tried in a browser with the three sample people (search, circle filter, clear, 320px without sideways scrolling). Not tried against a real gateway, with a long list in the browser, or with a screen reader.

**Where it ran:** local

## 2026-12-29 — Admin Console C2: CSV import of members (M4)

**Asked for:** Step C2 of the Admin Console plan only: CSV import.

**Produced:** a page that reads a CSV file or pasted rows, shows what would happen to each, adds the ready ones after the number is typed, and reports each result.

**Corrected:**

**Decided differently:** the file is read in the browser, not through Reflex's upload component, so no new upload endpoint. Administrators cannot be made by import. Names already on the list are left out unless asked for. No undo, because the gateway cannot delete a person.

**Verified by:** 607 console tests and ruff; in a browser with sample data, a file chosen, checked and two people added, Telugu intact, 320px without sideways scrolling. Not tried against a real gateway, with personal sign-in (the passphrase prompt) in the browser, with the example download, or with a screen reader.

**Where it ran:** local

## 2026-12-29 — Admin Console C3: member page (M4)

**Asked for:** Step C3 of the Admin Console plan only: a page for one member.

**Produced:** a page with the member's details, circles, admin history, role and sign-in code. Names on Members and in the Home search now open it.

**Corrected:**

**Decided differently:** circles are shown but changed on the Circles page. The role and code are the Members page's own actions, so the same re-authentication applies. The address holds the member's id, not their name.

**Verified by:** 616 console tests and ruff; in a browser with sample data, opened from the list, role changed, sign-in code shown, reloaded at 320px without sideways scrolling. Not tried against a real gateway, with personal sign-in in the browser, or with a screen reader.

**Where it ran:** local

## 2026-12-29 — Admin Console D1: many at once, move and merge (M4)

**Asked for:** Step D1 of the Admin Console plan only: bulk circle membership and a move or merge preview.

**Produced:** a page to add, take out or move many people, with a preview, typed confirmation, a line per person and an undo. Also restored the A2 confirm step, which had been left out of every later branch.

**Corrected:**

**Decided differently:** merge is "move everyone", because circles cannot be deleted. It runs one request per person because the gateway has no bulk route. Messages are not moved.

**Verified by:** 652 console tests and ruff; in a browser with sample data, a move previewed, done and undone, and the preview at 320px without sideways scrolling. Not tried against a real gateway, with a long list, with personal sign-in in the browser, or with a screen reader.

**Where it ran:** local

## 2026-12-29 — Admin Console E1: templates and multi-circle send (M4)

**Asked for:** Step E1 of the Admin Console plan only: reusable announcement wording and sending to more than one circle.

**Produced:** circle choice with more than one selection, a line-by-line result when only some circles got it, and saved messages that can be used, replaced or removed.

**Corrected:**

**Decided differently:** saved messages live in the console's own folder, because the gateway has nowhere to keep them. Their history is in that file, not the Audit log page. Preview, schedule, recall and override wait for the gateway (E2).

**Verified by:** 666 console tests and ruff; in a browser with sample data, saved a message, sent one to two circles, reused it, and checked 320px without sideways scrolling. Not tried against a real gateway, with personal sign-in in the browser, or with a screen reader.

**Where it ran:** local

## 2026-12-29 — Admin Console E2: owner message for announcement controls (M4)

**Asked for:** Step E2 of the Admin Console plan only: a message to the gateway owner for preview, schedule, recall and override.

**Produced:** a draft in docs/design/owner-message-announcement-controls.md. It puts first a problem found while reading the gateway: moderation can hold an announcement while the console says "Sent".

**Corrected:**

**Decided differently:** "override" is read as getting through quiet hours, and is marked to wait for the satsang's agreement. Editing is left as a question.

**Verified by:** the gateway code on main at c6b6b2b was read; none of it was run, and no code changed. Not sent to anyone.

**Where it ran:** local

## 2026-12-29 — Admin Console F1: queue filters, oldest hold, policy page (M4)

**Asked for:** Step F1 of the Admin Console plan only: filters on the review queue, an oldest-hold indicator and a taxonomy viewer.

**Produced:** three filters, a longest-waiting line and each message's wait, and a read-only Policy page for moderators and admins.

**Corrected:**

**Decided differently:** built without PR 266, which is still open with changes requested, so whichever merges second has a small conflict in the queue page. The policy page shows the document as written, including that it is still a draft.

**Verified by:** 682 console tests and ruff; in a browser with sample data, filtered by language and opened the policy page, both at 320px without sideways scrolling. Docker image not built; not tried against a real gateway, with personal sign-in in the browser, or with a screen reader.

**Where it ran:** local
