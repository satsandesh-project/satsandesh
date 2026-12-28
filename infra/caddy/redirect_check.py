"""Client half of test_tls_internal.sh's redirect checks: runs INSIDE the test network.

usage: redirect_check.py <http|https> <connect-host> <public-netloc> [root.crt]

The elder app answers a page address typed without its trailing slash (/sing) with a 307 to an
absolute http:// URL, because its server does not learn that the browser used HTTPS. This asks
for such pages the way a browser does (Host = the published name and port), checks where Caddy
sends it, and follows: the published port speaks only the scheme the client started with, so a
redirect that changes scheme fails here exactly as it does in a browser.
Exits 0 only if every check passed.
"""

import http.client
import ssl
import sys
from urllib.parse import urljoin, urlsplit

scheme, host, netloc = sys.argv[1:4]
context = ssl.create_default_context(cafile=sys.argv[4]) if scheme == "https" else None
failures = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {scheme}: {name}  {detail}")
    if not ok:
        failures.append(name)


def fetch(url_scheme, target):
    """GET `target` on the published port's listener, speaking `url_scheme` to it."""
    port = 443 if scheme == "https" else 80
    if url_scheme == "https":
        conn = http.client.HTTPSConnection(host, port, context=context, timeout=10)
    else:
        conn = http.client.HTTPConnection(host, port, timeout=10)
    conn.request("GET", target, headers={"Host": netloc})
    resp = conn.getresponse()
    return resp.status, resp.getheader("Location"), resp.read().decode()


for asked, landed in (("/sing", "/sing/"), ("/satsang", "/satsang/"), ("/sing?x=1", "/sing/?x=1")):
    try:
        status, location, _ = fetch(scheme, asked)
        want = f"{scheme}://{netloc}{landed}"
        check(
            f"{asked} redirects to the same scheme, host and port",
            status == 307 and location == want,
            f"status={status} location={location} want={want}",
        )
        there = urlsplit(location or "")
        target = there.path + (f"?{there.query}" if there.query else "")
        status, _, body = fetch(there.scheme or scheme, target)
        check(
            f"{asked}: following the redirect reaches the page",
            status == 200 and body == f"ELDER-APP {landed}",
            f"status={status} body={body.strip()[:60]!r}",
        )
    except Exception as e:  # noqa: BLE001
        check(f"{asked} redirect", False, repr(e))

# A path that starts with // must not turn into a redirect to another site. This is why the
# Caddyfile rewrites the scheme and does not make Location relative: "//satsang/" on its own
# means "the host called satsang" to a browser.
try:
    status, location, _ = fetch(scheme, "//satsang")
    goes_to = urlsplit(urljoin(f"{scheme}://{netloc}/", location or "")).netloc
    check(
        "//satsang is not redirected to another site",
        status == 307 and goes_to == netloc,
        f"status={status} location={location}",
    )
except Exception as e:  # noqa: BLE001
    check("//satsang is not redirected to another site", False, repr(e))

sys.exit(1 if failures else 0)
