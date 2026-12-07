"""Build the elder app once, then serve it without rebuilding: for hosts with little memory.

`reflex run --env prod` compiles the pages AND runs the frontend build (Vite) every time it
starts. On Render's free plan (512 MB) that start-time build runs out of memory. This splits
it in two, the same steps `reflex run --env prod` takes, just at different times:

    python render_app.py build    # in the Docker build (more memory): compile + Vite build
    python render_app.py serve    # at start: only the backend, serving the built frontend

Used by Dockerfile.render only; the campus Dockerfile still uses `reflex run --env prod`.

GATEWAY_PUBLIC_URL and REFLEX_API_URL are baked into the built pages, so they must be set
at BUILD time (Dockerfile.render takes them as build args).
"""

import os
import sys
from pathlib import Path

from reflex_base import constants
from reflex_base.environment import environment


def build() -> None:
    from reflex.reflex import _compile_app
    from reflex.utils import build as frontend_build

    environment.REFLEX_ENV_MODE.set(constants.Env.PROD)
    _compile_app(avoid_dirty_check=False)
    frontend_build.setup_frontend_prod(Path.cwd())


def serve() -> None:
    from reflex.utils import exec as reflex_exec
    from reflex_base.config import get_config

    port = int(os.environ.get("PORT", "3000"))
    environment.REFLEX_ENV_MODE.set(constants.Env.PROD)
    environment.REFLEX_SKIP_COMPILE.set(True)
    get_config()._set_persistent(frontend_port=port, backend_port=port)
    reflex_exec.run_backend_prod(
        "0.0.0.0",
        port,
        get_config().loglevel.subprocess_level(),
        mount_frontend_compiled_app=True,
    )


if __name__ == "__main__":
    {"build": build, "serve": serve}[sys.argv[1]]()
