# Draft for Veerendra: what the Audit log page cannot show yet

**Status:** draft, not sent.

The console now has a read-only `/audit` page over `GET /admin/actions`. It reads the whole log
(200 at a time, up to 5,000) and filters in the console. Four gaps need the gateway:

1. **Unrecorded actions.** Thoughts (save, publish), exemplars (add, switch off) and karaoke
   actions (#168) write no audit row. Proposal: new kinds `thought.save`, `thought.publish`,
   `exemplar.add`, `exemplar.deactivate`, `karaoke.decide`, `karaoke.session_change`, with
   target types `thought`, `exemplar`, `karaoke`, written in the same transaction as the change.
2. **Moderation decisions** are only in `moderation_events`, per message. Proposal:
   `GET /admin/moderation-actions?cursor=&limit=` returning moderator events newest first
   (actor, message ID, label, action, note, time), with no message text.
3. **Reason.** Proposal: an optional `reason` (1 to 500 characters) on role change, member
   removal and announcement, stored in `details.reason`.
4. **Server filters.** Proposal: `actor_id`, `action`, `target_type`, `since`, `until` on
   `GET /admin/actions`, and `actor_name` in each row, so the console stops reading everything.

**Who may call:** site admin with a signed token, as today.
**Migration:** widen `ck_admin_actions_action` and `ck_admin_actions_target_type`.
**Until then:** the page says which actions are not recorded and that no reason is recorded.
