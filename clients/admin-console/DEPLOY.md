# Deploying the admin console

The console (review queue, Members, Circles, Announcements) runs next to the base stack with
`docker-compose.console.yml`. It adds two services and changes nothing that is already deployed:

| Service | What it is | Reachable from |
|---|---|---|
| `admin-console` | this Reflex app, `--env prod`, port 3001 | inside the compose network only |
| `console-proxy` | its own Caddy: HTTPS (internal CA) + username and password | `https://CONSOLE_HOST:CONSOLE_HOST_PORT` (default port 8444) |

The console calls the gateway at `http://gateway:8000` **inside** the network. The gateway's
`/admin*` routes are therefore not routed by the elder app's Caddy, and `infra/caddy/Caddyfile`
and `docker-compose.tls.yml` are untouched. The two overlays can be layered together.

## What it protects, and what it does not

- **The password is the only thing in front of the console.** The console has no login of its
  own and acts with one admin's signed token, so anyone past the password has that admin's
  powers: hold and release messages, add people, change circles, send announcements. That is
  why the proxy serves **HTTPS only**; over plain HTTP the password would cross the network in
  the clear. Keep the port on the campus network or VPN, never forwarded to the internet.
- **Every action is recorded as the token's admin.** One token, one shared username: the audit
  log (`admin_actions`, `moderation_events`) cannot tell two people using the console apart.
  Per-person console logins are not built (`docs/security-checklist.md` B5).
- **No limit on password guesses.** Caddy has none built in. A long random password and the
  slow bcrypt hash are the defence; the address is on the campus network only.
- **The token lasts 30 days and cannot be revoked** (`services/gateway/OPEN_QUESTIONS.md` #33).
  When it expires the console says the token was not accepted; renew it (below).

## One-time setup

All commands run on the server, in the repo directory, with the base stack already up.

**1. An admin user and their token.** The admin must be a row in `users`. If they have no
account yet, make one; then promote them and print a signed token:

```bash
ID=$(python3 -c "import uuid; print(uuid.uuid4())")
docker compose exec -T postgres sh -c "psql -U \$POSTGRES_USER -d \$POSTGRES_DB -c \"insert into users (id, name, preferred_language, role) values ('$ID', 'Console Admin', 'en', 'elder');\""
docker compose exec -T gateway python -m app.admin_org --promote "$ID"
docker compose exec -T gateway python -m app.tokens "$ID"
```

**2. A password and its hash.** Pick a long random password, give it to the admins privately,
and keep only its hash:

```bash
docker run --rm caddy:2-alpine caddy hash-password --plaintext 'the-password'
```

**3. `.env`** (never committed). The hash contains `$`, so it MUST be in single quotes, or
Compose reads parts of it as variables:

```bash
CONSOLE_HOST=10.110.11.31                 # the address or name admins type; the certificate is made for it
CONSOLE_HOST_PORT=8444                    # optional; the one port to allow through the firewall
CONSOLE_USERNAME=admin                    # optional
CONSOLE_PASSWORD_HASH='$2a$14$...'        # from step 2, in single quotes
CONSOLE_GATEWAY_TOKEN=eyJ...              # from step 1
CONSOLE_ELDER_APP_URL=https://10.110.11.31:8443   # optional: the elder app's address, for Sign-in QR codes
```

Compose refuses to start the console without `CONSOLE_HOST`, `CONSOLE_PASSWORD_HASH` and
`CONSOLE_GATEWAY_TOKEN`.

**Do not use `localhost` as `CONSOLE_HOST`**, even to try it on a laptop: use `127.0.0.1`. On an
HTTPS page, Reflex's frontend rewrites a `localhost` backend address to the page's host *without
its port*, so the console connects to `wss://localhost/_event` (port 443), finds nothing, and
shows "Cannot connect to server". An IP address or a real name is left alone.

**4. Start it:**

```bash
docker compose -f docker-compose.yml -f docker-compose.console.yml up -d --build admin-console console-proxy
docker compose -f docker-compose.yml -f docker-compose.console.yml ps admin-console console-proxy
```

The first start compiles the frontend (a minute or two) before `admin-console` reports healthy.

**5. Let admins trust the certificate.** It comes from this proxy's own internal CA, kept in the
`console_pki` volume. Copy the root out and install it on each admin's laptop (as
`infra/caddy/README.md` describes for the elder app's HTTPS); until then the browser warns.

```bash
docker compose -f docker-compose.yml -f docker-compose.console.yml cp console-proxy:/data/caddy/pki/authorities/local/root.crt ~/console-root.crt
```

**6. Open the port** `CONSOLE_HOST_PORT`/tcp in the host firewall, if it has one (needs root;
`infra/deploy/deploy.sh` opens only 22 and 80).

## Check it

From an admin's laptop on the campus network:

- `https://CONSOLE_HOST:8444` asks for the username and password; a wrong one gets 401.
- With the password, the review queue's header says "Gateway — http://gateway:8000", not
  "Fixtures — not connected to a gateway".
- The Members page lists real people; the review queue shows what is held.
- `http://CONSOLE_HOST:8444` (plain HTTP) does not load the console.
- The elder app's address with `/admin/users` still answers 404: `/admin*` is not public.

## Renewing the token (every 30 days)

```bash
docker compose exec -T gateway python -m app.tokens "$ID"     # put the new token in .env
docker compose -f docker-compose.yml -f docker-compose.console.yml up -d admin-console
```

## If the build cannot download

`reflex init` downloads bun and the frontend packages during the build. On a network that
inspects HTTPS with its own certificate, those downloads fail certificate checks. This Dockerfile
does **not** switch verification off (the elder app's does, for one step). Instead, build on top
of a base image that trusts that network's certificate:

```dockerfile
FROM python:3.11-slim
COPY network-ca.crt /usr/local/share/ca-certificates/network-ca.crt
RUN update-ca-certificates
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt PIP_CERT=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt
```

Tag it `python:3.11-slim` on that build host only (`docker pull python:3.11-slim` undoes it).
