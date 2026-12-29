"""The written moderation policy, shown as it is in `docs/policy-taxonomy.md`. Route `/policy`.

Read only: the policy changes by pull request. The few Markdown shapes that file uses
(headings, paragraphs, lists, one table) are drawn here, so no extra package is needed.
"""

from __future__ import annotations

import dataclasses
import os
import re
from pathlib import Path

import reflex as rx

from admin_console.org import ui
from admin_console.org.ui import COLOR

ROUTE = "/policy"


@dataclasses.dataclass
class Block:
    kind: str  # "heading", "text", "item" or "table"
    text: str = ""
    rows: list[str] = dataclasses.field(default_factory=list)  # a table row, as one sentence


def _path() -> Path:
    named = os.environ.get("CONSOLE_TAXONOMY_FILE", "")
    if named:
        return Path(named)
    return Path(__file__).resolve().parents[3] / "docs" / "policy-taxonomy.md"


def read() -> str:
    """Raises OSError or UnicodeError."""
    return _path().read_text("utf-8")


def _plain(text: str) -> str:
    text = text.replace("**", "").replace("`", "")
    # _emphasis_ only at word edges, so D_DISPUTATIONAL keeps its underscore.
    return re.sub(r"(?<!\w)_(.+?)_(?!\w)", r"\1", text).strip()


def parse(source: str) -> list[Block]:
    blocks: list[Block] = []
    for chunk in re.split(r"\n\s*\n", source.replace("\r\n", "\n")):
        lines = [line.strip() for line in chunk.split("\n") if line.strip()]
        if not lines:
            continue
        if lines[0].startswith("|"):
            cells = [[_plain(c) for c in line.strip("|").split("|")] for line in lines]
            head, body = cells[0], cells[2:]  # the second line is only dashes
            rows = [
                f"{row[0]} — " + ". ".join(f"{h}: {v}" for h, v in zip(head[1:], row[1:]))
                for row in body
            ]
            blocks.append(Block("table", rows=rows))
        elif lines[0].startswith("#"):
            blocks.append(Block("heading", _plain(lines[0].lstrip("#"))))
            if len(lines) > 1:
                blocks.extend(parse("\n".join(lines[1:])))
        elif lines[0].startswith("- "):
            items: list[str] = []
            for line in lines:
                if line.startswith("- "):
                    items.append(line[2:])
                else:
                    items[-1] += " " + line
            blocks.extend(Block("item", _plain(item)) for item in items)
        else:
            blocks.append(Block("text", _plain(" ".join(lines))))
    return blocks


class PolicyState(rx.State):
    blocks: list[Block] = []
    problem: str = ""

    def load(self) -> None:
        try:
            self.blocks, self.problem = parse(read()), ""
        except (OSError, UnicodeError):
            self.blocks = []
            self.problem = "The policy file could not be read. Ask whoever runs the server."


def _block(block: rx.Var) -> rx.Component:
    return rx.match(
        block.kind,
        ("heading", rx.heading(block.text, size="4", as_="h2", margin_top="20px")),
        ("item", rx.text("• ", block.text, style={"margin_top": "6px"})),
        (
            "table",
            rx.box(
                rx.foreach(
                    block.rows,
                    lambda row: rx.text(
                        row,
                        style={"padding": "10px 0", "border_bottom": f"1px solid {COLOR['line']}"},
                    ),
                )
            ),
        ),
        rx.text(block.text, style={"margin_top": "8px"}),
    )


def policy_page() -> rx.Component:
    return ui.page(
        ROUTE,
        ui.heading("Policy", "What the filter is meant to allow and hold, as written."),
        ui.banner(PolicyState.problem, PolicyState.problem != ""),
        ui.card(rx.foreach(PolicyState.blocks, _block), overflow_wrap="anywhere"),
        on_mount=PolicyState.load,
    )
