"""
Who may open what, and how the menu is grouped. Plain data, so it can be read at a glance.

The gateway enforces roles for real. The console applies the same rule first, so a moderator
is not shown pages that would only fail. Anything not listed here is for admins only.
"""

from __future__ import annotations

# Group -> routes, in menu order. Routes still in open pull requests are listed already.
GROUPS = [
    ("", ("/",)),  # Home stands alone, above the groups
    ("Review", ("/review", "/appeals", "/examples", "/policy")),
    ("People", ("/members", "/circles", "/contacts")),
    ("Messages", ("/announce", "/library")),
    ("System", ("/status", "/alerts", "/health", "/incidents")),
    ("Records", ("/audit", "/erasure", "/digest")),
]
UNGROUPED = "More"

# What a moderator may open: the gateway's `require_moderator` routes, and their own sign-in.
MODERATOR_ROUTES = {"/review", "/appeals", "/examples", "/policy", "/security"}
# The same rule for page states, by the module that defines them.
MODERATOR_MODULES = {
    "admin_console.admin_console",  # the review queue
    "admin_console.bhajan.ui",
    "admin_console.exemplars",
    "admin_console.taxonomy",  # the written policy
    "admin_console.appeals.ui",
    "admin_console.signin.page",
    "admin_console.signin.security",
}


def _allowed(role: str, name: str, for_moderators: set[str]) -> bool:
    if role == "admin":
        return True
    return role == "moderator" and name in for_moderators


def route_allowed(role: str, path: str) -> bool:
    return _allowed(role, path.rstrip("/") or ("/" if path else ""), MODERATOR_ROUTES)


def state_allowed(role: str, module: str) -> bool:
    return _allowed(role, module, MODERATOR_MODULES)


def landing(role: str) -> str:
    """Where someone is sent from a page that is not theirs. Home is for admins."""
    return "/review" if role == "moderator" else "/"


def grouped(links: list[tuple[str, str]]) -> list[tuple[str, list[tuple[str, str]]]]:
    """(group, its links) for the pages that exist. A route nobody has grouped goes to More."""
    by_route = {route: (label, route) for label, route in links}
    out = []
    for name, routes in GROUPS:
        here = [by_route.pop(route) for route in routes if route in by_route]
        if here:
            out.append((name, here))
    if by_route:
        out.append((UNGROUPED, list(by_route.values())))
    return out
