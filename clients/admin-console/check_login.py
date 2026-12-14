"""Ask a running console for its pages without a password; every answer must be a refusal.

    python check_login.py https://satsandesh-console.onrender.com

Sends no password and changes nothing. Exits 1 if anything was let through.
"""

import base64
import http.client
import os
import sys
from urllib.parse import urlsplit

PATHS = [
    "/",
    "/members",
    "/members/",
    "/circles",
    "/announcements",
    "/favicon.ico",
    "/sitemap.xml",
    "/ping",
    "/_health",
    "/_upload",
    "/no-such-page",
    "/_event",
    "/_event/?EIO=4&transport=polling",
]
WEBSOCKET_PATH = "/_event/?EIO=4&transport=websocket"
WRONG = "Basic " + base64.b64encode(b"admin:not-the-password").decode()


def status(base: str, method: str, path: str, headers: dict[str, str]) -> int:
    url = urlsplit(base)
    cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = cls(url.netloc, timeout=90)  # a sleeping Render service takes about a minute
    try:
        conn.request(method, path, headers=headers)
        return conn.getresponse().status
    finally:
        conn.close()


def check(base: str) -> list[str]:
    """What got through; empty when everything was refused."""
    websocket = {
        "Connection": "Upgrade",
        "Upgrade": "websocket",
        "Sec-WebSocket-Version": "13",
        "Sec-WebSocket-Key": base64.b64encode(os.urandom(16)).decode(),
    }
    attempts = [("GET", path, {}, {401}) for path in PATHS]
    attempts += [("GET", "/", {"Authorization": WRONG}, {401})]
    attempts += [("POST", "/_upload", {"Content-Length": "0"}, {401})]
    attempts += [("OPTIONS", "/", {}, {401})]
    # 403 where the server cannot put a status on a refused handshake.
    attempts += [("GET", WEBSOCKET_PATH, websocket, {401, 403})]
    attempts += [("GET", WEBSOCKET_PATH, {**websocket, "Authorization": WRONG}, {401, 403})]

    failures = []
    for method, path, headers, refused in attempts:
        got = status(base, method, path, headers)
        note = " (websocket)" if "Upgrade" in headers else ""
        note += " (wrong password)" if "Authorization" in headers else ""
        print(f"{got}  {method} {path}{note}")
        if got not in refused:
            failures.append(f"{method} {path}{note} answered {got}")
    return failures


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    problems = check(sys.argv[1])
    print("\n".join(["LET THROUGH:", *problems]) if problems else "All refused without a password.")
    sys.exit(1 if problems else 0)
