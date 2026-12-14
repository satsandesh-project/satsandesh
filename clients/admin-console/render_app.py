"""Run the console on Render's free plan (512 MB), behind a username and password.

    python render_app.py build    # in the Docker build (more memory): compile + Vite build
    python render_app.py serve    # at start: the backend and the built pages, behind the login

Two differences from `reflex run --env prod`, which the campus Dockerfile uses: the frontend is
built in the image build instead of at every start (that build runs out of memory on 512 MB,
see clients/elder-app/render_app.py), and every request goes through render_auth.LoginGate.

REFLEX_API_URL is baked into the built pages, so it must be set at BUILD time.
"""

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def build() -> None:
    from reflex.reflex import _compile_app
    from reflex.utils import build as frontend_build
    from reflex_base import constants
    from reflex_base.environment import environment

    environment.REFLEX_ENV_MODE.set(constants.Env.PROD)
    _compile_app(avoid_dirty_check=False)
    frontend_build.setup_frontend_prod(Path.cwd())


def create_app():
    """The ASGI app the server runs: Reflex's, wrapped in the login."""
    sys.path.insert(0, str(HERE))
    from render_auth import LoginGate, load_credentials

    username, password = load_credentials()

    from admin_console.admin_console import app

    return LoginGate(app(), username, password)


def serve() -> None:
    sys.path.insert(0, str(HERE))
    from render_auth import load_credentials

    load_credentials()  # stop here, with the reason, before any server starts

    from admin_console.source import build_source_from_env

    build_source_from_env()  # likewise for a missing gateway URL or token

    from reflex.utils import exec as reflex_exec
    from reflex_base import constants
    from reflex_base.config import get_config
    from reflex_base.environment import environment

    port = int(os.environ.get("PORT", "3001"))
    environment.REFLEX_ENV_MODE.set(constants.Env.PROD)
    environment.REFLEX_SKIP_COMPILE.set(True)
    environment.REFLEX_MOUNT_FRONTEND_COMPILED_APP.set(True)
    get_config()._set_persistent(frontend_port=port, backend_port=port)
    # One worker: it is what fits in 512 MB, and the login cookie is signed per process.
    os.environ["GRANIAN_WORKERS"] = "1"
    reflex_exec.run_granian_backend_prod(
        "0.0.0.0",
        port,
        get_config().loglevel.subprocess_level(),
        app_target=f"{HERE / 'render_app.py'}:create_app",
    )


if __name__ == "__main__":
    {"build": build, "serve": serve}[sys.argv[1]]()
