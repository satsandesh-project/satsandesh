# Draft for Veerendra: roles, ending access, and audit coverage

*Not posted. For Sainathan to send. Gateway facts checked on `main` at c6b6b2b, 2026-12-28.*

The Admin Console is being made the one place to run the organisation. Three things it needs are
in the gateway and contracts, so they are yours. In order of urgency:

1. **Ending someone's access** (a lost phone or laptop).
2. **Audit coverage** (the satsang calls first: the types already exist).
3. **Two new roles.**

This replaces the gateway requests in my earlier audit-log and sign-in drafts. The compose and
volume change in the sign-in draft still stands on its own.

## 1. Ending access

**Today.** A signed token lives 30 days (`AUTH_TOKEN_TTL_SECONDS`) and cannot be revoked. Demoting
someone stops their staff routes on the next request, but the token still works as that person.
The only full stop is changing `JWT_SECRET`, which signs everyone out.

**Ask.**

| Route | Who | Body | Effect |
|---|---|---|---|
| `POST /admin/users/{id}/sign-out-everywhere` | admin; superadmin if the target is an admin | `{reason?}` | `token_version += 1`, and delete any pending claim code |
| `POST /admin/users/{id}/suspend` | same | `{reason}` | sets `suspended_at`; refused until restored |
| `POST /admin/users/{id}/restore` | same | `{reason?}` | clears it |

- **Migration:** `users.token_version` (integer, default 0), `users.suspended_at` (timestamp, null).
- **Token:** add a `ver` claim; `_user_from_signed_token` already reads the row, so compare there.
  A token with no `ver` counts as 0, so nobody is signed out by the upgrade.
- **Suspension must also refuse the bare-UUID path.** `AUTH_MODE` is still `legacy` by default, so
  `token_version` alone would not stop someone using the old id on elder routes. Your #275 does
  this for `erased_at` in both branches of `auth.py`; the same place would work.
- **Also:** close the person's open WebSockets and stop their push notifications. Nobody may
  suspend themselves, and the last admin cannot be suspended.
- Suspension is the console's "remove member": nothing is deleted, and restore undoes it.

## 2. Audit coverage

`admin_actions` records user, circle, membership, announcement and first-admin changes. Missing:

| Change | Recorded today | Ask |
|---|---|---|
| Satsang create, cancel, end, new key | only `created_by`; the four `session.*` kinds (#183) are never written | call `record_admin_action`; no contract or migration change |
| Moderation release, block | `moderation_events`, per message | `GET /admin/moderation-actions?cursor=&limit=`: actor, message id, label, action, note, time, **no message text** |
| Exemplar add, switch off | `added_by`, `deactivated_by` | `exemplar.add`, `exemplar.deactivate` |
| Thought save, publish | `created_by`; publish has no actor | `thought.save`, `thought.publish` |
| Karaoke song and session changes, suggestion decision | `created_by`, `decided_by`; edits, start, add song and cancel have no actor | `karaoke.song_change`, `karaoke.session_change`, `karaoke.decide` |
| Claim code redeemed; token made with `python -m app.tokens` | nothing | `user.claim_redeemed`, `user.token_cli` |
| Console sign-in | container log only | `POST /admin/audit/sign-in` (moderator or admin, `{"surface": "console"}`) |
| Sign out everywhere, suspend, restore | (new) | `user.sign_out_all`, `user.suspend`, `user.restore` |

- **Migration:** widen `ck_admin_actions_action` and `ck_admin_actions_target_type` (new types:
  `message`, `exemplar`, `thought`, `karaoke`). Contract, mock, `ADMIN_ACTIONS` and migration in
  one PR, since the gateway tests compare the lists. Take the next free contract version.
- **Reason:** an optional `reason` (1 to 500 characters) on role change, member removal and
  announcement, kept in `details.reason`. No column needed. For the `DELETE`, a JSON body rather
  than a query string, so free text stays out of access logs.
- **Reading it:** `actor_id`, `action`, `target_type`, `since`, `until` on `GET /admin/actions`,
  and `actor_name` in each row. Today the console reads the whole log and filters itself.
- **Erasure (#275)** rewrites rows to remove an erased person's name. The console's Audit page
  should say that this is the one exception to "never edited". No change asked.

## 3. Roles: `superadmin` and `observer`

**Today.** `users.role` is `elder`, `moderator` or `admin`, and any admin can make another admin.

| Role | May |
|---|---|
| `superadmin` (the organisation liaison) | everything an admin may, and alone: grant or remove `admin` and `superadmin` |
| `admin` | as today, except granting or removing `admin` |
| `moderator` | as today |
| `observer` (read only) | `GET` users, circles, actions and metrics. No changes, no held message text, no exports |

- **Migration:** widen `ck_users_role` and the contract's role enum. Keep "at least one
  superadmin" as you keep "at least one admin" now. First one by CLI, like
  `app.admin_org --promote`; please ask the organisation to name a second.
- **Every role comparison must learn them.** I found them in `admin_org.py` (`require_admin`,
  the last-admin check), `moderation.py`, `satsang.py` (`_PRIVILEGED`, also used by
  `satsang_questions.py`), `karaoke.py` (`_MOD_ROLES`) and `db/repository.py`. One shared
  helper would be safer.
- Older clients that parse the role enum will reject the new values until updated.

## What the console does meanwhile

These are on my branches, not yet merged:

- **Ending access:** the console README says to demote. It cannot stop the token itself.
- **Audit:** the Audit log page says which changes are not recorded and that there is no reason.
- **Roles:** offers only `elder`, `moderator` and `admin`. With per-person sign-in, a role it does
  not know gets no page.

Once your routes exist I will add the buttons, filters and the two roles on the console side.
