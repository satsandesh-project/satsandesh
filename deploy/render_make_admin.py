"""Make the first organiser (admin) on the Render deployment, from your own laptop.

Render's free plan has no shell on the server, so this connects to the Neon database directly.
Run it in your own terminal (it asks for the Neon connection string without showing it):

    A:/satsandesh-dev/venv/Scripts/python.exe deploy/render_make_admin.py "Your name"

Before running: open the app on Render once and save your name there, so your user exists.

It promotes the newest user with that exact name to admin, then writes a signed admin token
(for the /sing-admin page) to A:/satsandesh-dev/render-admin-token.txt. The token is signed
with the JWT_SECRET from A:/satsandesh-dev/render-secrets.txt, which must be the same value
you pasted into Render. Nothing secret is printed.
"""

import getpass
import os
import sys
from pathlib import Path

SECRETS = Path("A:/satsandesh-dev/render-secrets.txt")
TOKEN_OUT = Path("A:/satsandesh-dev/render-admin-token.txt")
REPO = Path(__file__).resolve().parent.parent


def secret(name: str) -> str:
    lines = SECRETS.read_text().splitlines()
    return lines[lines.index(name) + 1].strip()


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    name = sys.argv[1]
    url = getpass.getpass("Neon connection string (hidden): ").strip()
    os.environ.update(
        DATABASE_URL=url,
        JWT_SECRET=secret("JWT_SECRET"),
        VAPID_PRIVATE_KEY=secret("VAPID_PRIVATE_KEY"),
        VAPID_PUBLIC_KEY=secret("VAPID_PUBLIC_KEY"),
        VAPID_SUBJECT="mailto:dev@example.com",
        MEDIA_STORAGE_ROOT=str(REPO / ".render-media-unused"),
    )
    sys.path[:0] = [str(REPO / "services" / "gateway"), str(REPO)]

    import sqlalchemy as sa
    from app.admin_org import promote_to_admin
    from app.db.base import SessionLocal
    from app.tokens import issue_token

    session = SessionLocal()
    try:
        row = session.execute(
            sa.text("select id from users where name = :n order by created_at desc limit 1"),
            {"n": name},
        ).first()
        if row is None:
            print(f'No user named "{name}" yet. Open the app on Render, save that name, retry.')
            return 1
        user = promote_to_admin(session, row.id)
        session.commit()
    finally:
        session.close()
    TOKEN_OUT.write_text(issue_token(user.id))
    print(f"{user.name} is now an admin. Admin token written to {TOKEN_OUT}")
    print("Open https://satsandesh-app.onrender.com/sing-admin and paste the token there.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
