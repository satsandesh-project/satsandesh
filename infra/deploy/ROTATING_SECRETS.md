# Rotating secrets

Written for `docs/security-checklist.md` B1 ("secrets are rotated when a member leaves the project
or a laptop is lost; write down the steps"). **None of these steps has been rehearsed.** They come
from reading what each secret does in `docker-compose*.yml` and `services/gateway/app/`; before
the pilot, run each once on a throwaway stack and date the result at the end of this file.

Rules for every rotation: generate the new value on the server, never in a chat, a ticket or a PR;
put it in the `.env` in the stack owner's own folder (mode 600), never in git; never `echo` it;
check the result by status code, not by printing the secret.

## When to rotate what

| Someone had | Rotate |
|---|---|
| a laptop with a copy of `.env` (lost, stolen, or a member left) | **everything below** |
| only an SSH login to the server | everything below (the `.env` is readable from the login), and the server login itself |
| only a Hugging Face account | `HF_TOKEN` |
| a satsang's stream key | that satsang's key (re-issue it, below); nothing else |
| the speaker's or an admin's signed-in token | wait for its expiry (30 days) or rotate `GATEWAY_JWT_SECRET` |

## The secrets

### `GATEWAY_JWT_SECRET` (the gateway's `JWT_SECRET`)

Signs every session token **and** every onboarding invite (the two formats cannot be confused,
but they share the key). Rotating it ends every signed session and every invite not yet used.

1. `openssl rand -hex 32` on the server; replace the value in `.env`.
2. `docker compose up -d --force-recreate gateway` (and nothing else: the gateway is the only
   container that reads it).
3. Every person needs a new token. A signed token is issued with `python -m app.tokens <user-uuid>`
   inside the gateway container, or by the sign-in claim flow (`POST /onboarding/claim`); say which you
   used. Invites must be made again.
4. Check: an old token gets `401` from `GET /me`, a new one `200`.

Only meaningful with `AUTH_MODE=jwt`. In the default `legacy` mode a user's UUID *is* their token
and rotating this secret changes nothing for them; that is the open finding B2-1 in
`services/gateway/SECURITY_PASS_WEEK12.md`.

### `POSTGRES_PASSWORD` and `DATABASE_URL`

The password is used only to create the database the first time (`initdb`); changing `.env`
afterwards does **not** change the database's password.

1. In the running database, as the database owner: `ALTER USER <POSTGRES_USER> PASSWORD '<new>';`
   typed into `psql` with `\password` so it is not in the shell history.
2. Put the same value in `POSTGRES_PASSWORD` and in `DATABASE_URL` in `.env`.
3. `docker compose up -d --force-recreate gateway` (the gateway holds a connection pool with the
   old password until it is recreated).
4. Check: `GET /health/ready` is `200`; a login with the old password is refused.

### `GATEWAY_VAPID_PRIVATE_KEY` / `GATEWAY_VAPID_PUBLIC_KEY` (web push)

Rotating **breaks every existing push subscription**: a browser's subscription is bound to the
public key it was made with, so every person has to subscribe again. Only rotate if the private
key may have been seen.

1. Generate a new pair with `vapid --gen` (py-vapid, as `.env.example` says).
2. Replace both in `.env` **and** in the shell the stack is started from if the stack's owner passes
   them there (staging's compose reads the keys from the shell as `GATEWAY_VAPID_*`, not from
   `.env`; check `docker compose config` before and after, comparing hashes, never printing).
3. Recreate the gateway; ask users to open the app so it resubscribes.

### `SATSANG_HOOK_SECRET`

Shared by the media server (nginx rendered config) and the gateway; it authorises the "a stream
started / ended" callbacks (`/sessions/ingest/*`, query `?secret=`).

1. New value, 16 or more characters, in `.env`.
2. Recreate **both** `satsang` and `gateway` in one command, **between satsangs** (a callback that
   arrives while they disagree is refused with `403`, and a satsang would not go live or end).
3. Check: publish a test stream; the satsang goes live.

### A satsang's stream key

Stored only as a hash. An admin or the satsang's speaker re-issues it from the admin page ("get
my key"); the old one stops working at once. Do it for any speaker whose key was shared by mistake.

### `HF_TOKEN`

Revoke it on huggingface.co, create a new one, put it in `.env`, and recreate the AI containers that
read it (`docker-compose.ai.yml`: speech, mt, render). Check that one of them starts offline-free.

## After any rotation

- `docker compose ps` shows everything healthy, and `GET /health/ready` is `200`.
- Search the logs for the old value is **not** possible without printing it; instead confirm the old
  credential is refused (the checks above).
- Write one line below: date, what was rotated, who, and what was checked.

## Rehearsal log

| Date | Secret | Where | By | Checked |
|---|---|---|---|---|
| | | | | |
