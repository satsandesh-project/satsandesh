"""What a change to many people would do, and doing it one person at a time. No screen here.

The gateway changes one membership per request, so a change can stop half-way. Nothing is
hidden when it does: every person gets a line, and what was done can be undone.
"""

from __future__ import annotations

import dataclasses

from admin_console.source import SourceError
from contracts.chat.circles import MembershipRole

GIVE_UP_AFTER = 3  # failures in a row: the server is not answering
MEMBER = MembershipRole.MEMBER.value


@dataclasses.dataclass
class Person:
    id: str
    name: str
    role: str  # their role in the circle they are in now
    ticked: bool = False


@dataclasses.dataclass
class Record:
    """One thing that was done, with what is needed to put it back."""

    id: str
    name: str
    role: str
    added: bool  # put into a circle they were not in
    removed: bool  # taken out of the circle


def people_word(count: int) -> str:
    return f"{count} {'person' if count == 1 else 'people'}"


def _names(people: list[Person]) -> str:
    shown = ", ".join(p.name for p in people[:10])
    return shown + (f" and {len(people) - 10} more." if len(people) > 10 else ".")


def preview(
    mode: str,
    chosen: list[Person],
    everyone: int,
    circle: str,
    target: str,
    target_is_announcement: bool,
    already: set[str],
) -> list[str]:
    count = people_word(len(chosen))
    if mode == "add":
        return [f"{count} will be added to “{circle}” as members: {_names(chosen)}"]
    if mode == "remove":
        return [
            f"{count} will be taken out of “{circle}” and stop receiving its messages: "
            f"{_names(chosen)}",
            "They stay in the community, and you can undo this.",
        ]
    lines = [f"{count} will be moved from “{circle}” to “{target}”: {_names(chosen)}"]
    there = sum(p.id in already for p in chosen)
    if there:
        lines.append(f"{there} already in “{target}” keep the role they have there.")
    senior = sum(p.id not in already and p.role != MEMBER for p in chosen)
    if senior:
        lines.append(f"{senior} keep a moderator or admin role in the new circle.")
    lines.append(f"Messages already sent stay in “{circle}”. New ones there will not reach them.")
    if len(chosen) == everyone:
        lines.append(f"This empties “{circle}”. The circle itself stays: it cannot be deleted.")
    if target_is_announcement:
        lines.append(f"In “{target}” only moderators and admins can post.")
    lines.append("You can undo this.")
    return lines


def change(
    source, mode: str, person: Person, circle: str, target: str, already: set[str]
) -> tuple[str, bool, Record | None]:
    """(what happened, whether it all worked, what to undo)."""
    record = Record(person.id, person.name, person.role, added=False, removed=False)
    if mode == "add":
        try:
            source.add_member(circle, person.id, MembershipRole(MEMBER))
        except SourceError as exc:
            return f"not added — {exc}", False, None
        record.added = True
        return "added", True, record
    if mode == "move" and person.id not in already:
        # Into the new circle first, so that a failure never leaves them in neither.
        try:
            source.add_member(target, person.id, MembershipRole(person.role))
        except SourceError as exc:
            return f"not moved — {exc}", False, None
        record.added = True
    try:
        source.remove_member(circle, person.id)
    except SourceError as exc:
        if record.added:
            return f"now in both circles, not taken out of the old one — {exc}", False, record
        return f"not {'moved' if mode == 'move' else 'removed'} — {exc}", False, None
    record.removed = True
    return "moved" if mode == "move" else "taken out", True, record


def put_back(source, mode: str, record: Record, circle: str, target: str) -> tuple[str, bool]:
    try:
        if record.removed:
            source.add_member(circle, record.id, MembershipRole(record.role))
        if record.added:
            source.remove_member(target if mode == "move" else circle, record.id)
    except SourceError as exc:
        return f"not undone — {exc}", False
    return "undone", True


def one_by_one(items: list, step) -> list[tuple]:
    """Run `step` on each, giving up after several failures in a row. Returns
    (item, what happened, whether it worked, the record if any)."""
    done, failed = [], 0
    for item in items:
        if failed >= GIVE_UP_AFTER:
            done.append((item, "not tried, the server stopped answering", False, None))
            continue
        text, ok, *rest = step(item)
        failed = 0 if ok else failed + 1
        done.append((item, text, ok, rest[0] if rest else None))
    return done
