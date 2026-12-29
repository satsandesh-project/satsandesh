# Draft to Veerendra: per-person console sign-in (A3)

*Not posted. For Sainathan to send.*

The console can now sign each admin in as themselves (`CONSOLE_SIGN_IN=personal`, off by default).
It needs no gateway change: it uses `POST /onboarding/claim` and `GET /me`. Three things are yours.

**1. `docker-compose.console.yml`**, on `admin-console`:

```yaml
    environment:
      CONSOLE_SIGN_IN: ${CONSOLE_SIGN_IN:-shared}
      CONSOLE_IDLE_MINUTES: ${CONSOLE_IDLE_MINUTES:-15}
    volumes:
      - console-state:/app/console-state
volumes:
  console-state:
```

Without the volume everyone sets up again after each recreate. Once all admins have set up,
`CONSOLE_GATEWAY_TOKEN` can be removed from the server.

**2. Record console sign-ins in the audit log.** Proposed: `POST /admin/audit/sign-in`
(signed token, moderator or admin; body `{"surface": "console"}`), writing one `admin_actions`
row. Needs a new action value, so a migration. Today failed and successful sign-ins appear only
in the console's container log.

**3. Ending a session early.** Tokens live 30 days and cannot be revoked, so a lost laptop can
only be handled by demoting the person. Proposed: `users.token_version` (integer, default 0),
put in the JWT and compared in `get_current_user`; `POST /admin/users/{id}/sign-out-everywhere`
(admin only) adds one. Until then the console's README says demote.
