"""Reading a list of people from CSV text, and deciding what would happen to each. Pure: no
screen and no server here."""

from __future__ import annotations

import csv
import dataclasses
import io
import unicodedata

from admin_console.org import ui
from contracts.chat.admin_org import MAX_NAME_LENGTH, MAX_STARTING_CIRCLES, SiteRole

MAX_BYTES = 100_000
MAX_ROWS = 200
COLUMNS = ("name", "language", "role", "circles")
TOO_BIG = f"That file is too big: {MAX_BYTES // 1000} KB and {MAX_ROWS} people at most."
EXAMPLE = (
    "name,language,role,circles\nExample Person,Telugu,elder,\nAnother Example,Hindi,moderator,\n"
)

READY, LEFT_OUT, PROBLEM = "Ready", "Left out", "Problem"
_ENGLISH = {"te": "Telugu", "hi": "Hindi", "en": "English"}


def fold(text: str) -> str:
    """So that capitals, spacing and the two ways of typing an accent do not matter."""
    return " ".join(unicodedata.normalize("NFC", text).split()).casefold()


def _languages() -> dict[str, str]:
    """Every accepted way of writing a language, to its code."""
    found = {}
    for code, name in ui.LANGUAGE_NAMES.items():
        found[fold(code)] = found[fold(name)] = code
    for code, name in _ENGLISH.items():
        found[fold(name)] = code
    return found


@dataclasses.dataclass
class Person:
    line: int
    name: str
    status: str
    why: str = ""
    language: str = "te"
    role: str = "elder"
    circle_ids: list[str] = dataclasses.field(default_factory=list)
    detail: str = ""


def read(text: str) -> list[dict[str, str]]:
    """The file's rows by column name. Raises ValueError, in plain words, for a file that
    cannot be trusted as a whole."""
    if len(text.encode("utf-8", "replace")) > MAX_BYTES:
        raise ValueError(TOO_BIG)
    if "\ufffd" in text:
        raise ValueError(
            "Some letters could not be read. Save the file as “CSV UTF-8” and choose it again."
        )
    text = text.lstrip("\ufeff")
    if not text.strip():
        raise ValueError("There is nothing to read yet.")
    first = text.lstrip().splitlines()[0]
    # A spreadsheet pastes with tabs, and some save with semicolons.
    delimiter = "\t" if "\t" in first else ";" if ";" in first and "," not in first else ","
    try:
        table = list(csv.reader(io.StringIO(text), delimiter=delimiter, strict=True))
    except csv.Error as error:
        raise ValueError(f"The file is not proper CSV ({error}).") from error
    table = [row for row in table if any(cell.strip() for cell in row)]
    header = [fold(cell) for cell in table[0]]
    while header and not header[-1]:
        header.pop()
    if "name" not in header:
        raise ValueError("The first line must name the columns, and one of them must be “name”.")
    unknown = [h for h in header if h not in COLUMNS]
    if unknown:
        raise ValueError(f"There is no column called “{unknown[0]}”. Use: {', '.join(COLUMNS)}.")
    if len(set(header)) != len(header):
        raise ValueError("A column is named twice.")
    if len(table) == 1:
        raise ValueError("The file has column names but no people.")
    if len(table) - 1 > MAX_ROWS:
        raise ValueError(f"Add {MAX_ROWS} people at a time at most. Split the file.")
    rows = []
    for cells in table[1:]:
        row = {column: "" for column in COLUMNS}
        row |= {column: cell.strip() for column, cell in zip(header, cells, strict=False)}
        row["extra"] = "yes" if any(c.strip() for c in cells[len(header) :]) else ""
        rows.append(row)
    return rows


def plan(
    rows: list[dict[str, str]],
    known_names: list[str],
    circles: list[tuple[str, str]],
    include_known: bool,
) -> list[Person]:
    """`circles` is (id, name). Nothing is guessed: an unclear row is a problem row."""
    languages = _languages()
    by_name: dict[str, list[tuple[str, str]]] = {}
    for circle_id, name in circles:
        by_name.setdefault(fold(name), []).append((circle_id, name))
    members, in_file, people = {fold(n) for n in known_names}, set(), []
    for number, row in enumerate(rows, start=1):
        person = Person(number, " ".join(row["name"].split()), READY)
        people.append(person)
        problems, names = [], []
        if not person.name:
            problems.append("There is no name.")
        elif len(person.name) > MAX_NAME_LENGTH or not person.name.isprintable():
            problems.append(f"A name is {MAX_NAME_LENGTH} ordinary letters at most.")
        if row["language"]:
            code = languages.get(fold(row["language"]))
            if code is None:
                problems.append(f"Unknown language “{row['language']}”.")
            person.language = code or person.language
        if row["role"]:
            person.role = fold(row["role"])
            if person.role == SiteRole.ADMIN.value:
                problems.append("Make someone an administrator one at a time, on Members.")
            elif person.role not in [r.value for r in SiteRole]:
                problems.append(f"Unknown role “{row['role']}”: elder or moderator.")
        for wanted in [c for c in row["circles"].split(";") if c.strip()]:
            found = by_name.get(fold(wanted), [])
            if len(found) != 1:
                what = "There are two circles called" if found else "There is no circle called"
                problems.append(f"{what} “{wanted.strip()}”.")
            elif found[0][0] not in person.circle_ids:
                person.circle_ids.append(found[0][0])
                names.append(found[0][1])
        if len(person.circle_ids) > MAX_STARTING_CIRCLES:
            problems.append(f"{MAX_STARTING_CIRCLES} circles at most.")
        if row["extra"]:
            problems.append("This line has more values than there are columns.")
        spoken = _ENGLISH.get(person.language, ui.language_name(person.language))
        person.detail = ", ".join([spoken, person.role, *names])
        key = fold(person.name)
        if problems:
            person.status, person.why = PROBLEM, " ".join(problems)
        elif not include_known and key in members:
            person.status, person.why = LEFT_OUT, "Someone of this name is already a member."
        elif not include_known and key in in_file:
            person.status, person.why = LEFT_OUT, "This name is twice in the file."
        in_file.add(key)
    return people
