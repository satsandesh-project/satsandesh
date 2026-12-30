# The moderator / admin console as a container (docker-compose.console.yml).
#
# Built from the REPO ROOT, like services/gateway/Dockerfile, because the console imports
# `contracts.chat.*` (admin_console/source.py, org/source.py), which lives outside its own
# directory. The root .dockerignore drops clients/ entirely, so this build reads its own
# Dockerfile.dockerignore (BuildKit's per-Dockerfile ignore file, next to this one) instead.
#
# Otherwise the same shape as clients/elder-app/Dockerfile: Reflex needs Node.js for its
# frontend toolchain and unzip for the bun runtime it installs.
FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl unzip ca-certificates gnupg \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY clients/admin-console/requirements.txt clients/admin-console/requirements.txt
RUN pip install --no-cache-dir -r clients/admin-console/requirements.txt

COPY contracts contracts
# Shown on the console's Policy page.
COPY docs/policy-taxonomy.md docs/
COPY clients/admin-console clients/admin-console
# `contracts` is imported as a top-level package from /app.
ENV PYTHONPATH=/app
WORKDIR /app/clients/admin-console

# Fetch bun and the frontend packages at build time, not on the first start. Unlike the elder
# app's Dockerfile this does NOT switch TLS verification off: a build host whose network
# intercepts HTTPS should trust that network's certificate in the base image instead (see
# clients/admin-console/DEPLOY.md, "If the build cannot download").
RUN rm -rf .web reflex.lock && reflex init

# Where personal sign-in keeps its encrypted accounts file. Mount a volume here, or everyone has
# to set up sign-in again each time the container is recreated.
ENV CONSOLE_STATE_DIR=/app/console-state

# --env prod is Reflex's single-port mode: the compiled frontend and Reflex's own state backend
# on ONE port, rxconfig's 3001 (clients/elder-app/Dockerfile explains the port model at length).
# Nothing publishes this port: only console-proxy reaches it, inside the compose network.
EXPOSE 3001

CMD ["reflex", "run", "--env", "prod", "--backend-host", "0.0.0.0"]
