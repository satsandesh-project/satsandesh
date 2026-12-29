"""Organisation admin pages: Members, Circles, Announcements.

Registered with one call from admin_console.py (`register_org_pages(app)`), so the
shared file carries one line for the whole feature."""

from __future__ import annotations

import reflex as rx


def register_org_pages(app: rx.App) -> None:
    from admin_console.org.announce import ANNOUNCE_ROUTE, announce_page
    from admin_console.org.bulk import bulk_page
    from admin_console.org.circles import BULK_ROUTE, CIRCLES_ROUTE, circles_page
    from admin_console.org.imports import IMPORT_ROUTE, import_page
    from admin_console.org.member import MEMBER_ROUTE, member_page
    from admin_console.org.members import MEMBERS_ROUTE, members_page

    app.add_page(members_page, route=MEMBERS_ROUTE, title="SatSandesh — Members")
    app.add_page(import_page, route=IMPORT_ROUTE, title="SatSandesh — Add many people")
    app.add_page(member_page, route=MEMBER_ROUTE, title="SatSandesh — Member")
    app.add_page(circles_page, route=CIRCLES_ROUTE, title="SatSandesh — Circles")
    app.add_page(bulk_page, route=BULK_ROUTE, title="SatSandesh — Change many at once")
    app.add_page(announce_page, route=ANNOUNCE_ROUTE, title="SatSandesh — Announcements")
