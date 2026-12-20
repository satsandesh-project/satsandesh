"""Make the first organiser (admin) on the Render deployment, from your own laptop.

Render's free plan has no shell on the server, so this connects to the Neon database directly.
Run it in your own terminal (it asks for the Neon connection string without showing it):

    A:/satsandesh-dev/venv/Scripts/python.exe deploy/render_make_admin.py YOUR-ID

Before running: open the app on Render once. YOUR-ID is the id on its home screen (Copy).

It promotes that user (by id, or the newest with that exact name) to admin, then writes a
signed admin token (for the /sing-admin page) to A:/satsandesh-dev/render-admin-token.txt.
The token is signed with the JWT_SECRET from A:/satsandesh-dev/render-secrets.txt, which must
be the same value you pasted into Render. Nothing secret is printed.
"""

import getpass
import os
import sys
import uuid
from pathlib import Path

SECRETS = Path("A:/satsandesh-dev/render-secrets.txt")
TOKEN_OUT = Path("A:/satsandesh-dev/render-admin-token.txt")
URL_FILE = Path("A:/satsandesh-dev/neon-url.txt")
REPO = Path(__file__).resolve().parent.parent


def secret(name: str) -> str:
    lines = SECRETS.read_text().splitlines()
    return lines[lines.index(name) + 1].strip()


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    name = sys.argv[1]
    # Read from a local file if present (pasting into a hidden prompt is unreliable on Windows),
    # otherwise ask. Either way, tidy what people commonly copy along with it.
    if URL_FILE.exists():
        url = URL_FILE.read_text(encoding="utf-8-sig")
        print(f"Using the connection string in {URL_FILE}")
    else:
        url = getpass.getpass("Neon connection string (hidden): ")
    url = url.strip().removeprefix("psql").strip().strip("'\"").strip()
    if not url.startswith(("postgresql://", "postgres://")):
        print("That does not look like a connection string: it must start with postgresql://")
        return 1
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
    from app.db.models import User
    from app.tokens import issue_token

    session = SessionLocal()
    try:
        # The gateway does not store the name typed in the app (a new user is created as "Test
        # Elder" on first contact), so the reliable key is the id shown on the app's home screen.
        try:
            user_id = uuid.UUID(name.strip())
        except ValueError:
            row = session.execute(
                sa.text("select id from users where name = :n order by created_at desc limit 1"),
                {"n": name},
            ).first()
            if row is None:
                print(f'No user "{name}". Pass your ID from the home screen of the app instead.')
                return 1
            user_id = row.id
        if session.get(User, user_id) is None:
            print("That ID is not on the server yet. Open the app on Render once, then retry.")
            return 1
        user = promote_to_admin(session, user_id)
        session.commit()
    finally:
        session.close()
    TOKEN_OUT.write_text(issue_token(user.id))
    print(f"{user.name} is now an admin. Admin token written to {TOKEN_OUT}")
    print("Open https://satsandesh-app.onrender.com/sing-admin and paste the token there.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
