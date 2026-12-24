"""The size check for the built app (tools/check_bundle_size.py) and the icons it protects."""

import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
import check_bundle_size as check  # noqa: E402

ASSETS = Path(__file__).resolve().parent.parent / "assets"


def _folder(tmp_path, sizes: dict[str, int]):
    for name, size in sizes.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
    return tmp_path


def test_a_build_under_the_limit_passes_and_names_its_biggest_files(tmp_path, capsys):
    folder = _folder(tmp_path, {"a.js": 3_000_000, "sub/b.css": 1_000, "c.png": 50_000})
    assert check.main([str(folder)]) == 0
    out = capsys.readouterr().out
    assert "3 files" in out and "2.91 MB" in out
    assert out.index("a.js") < out.index("c.png") < out.index("sub")


def test_a_build_over_the_limit_fails(tmp_path, capsys):
    folder = _folder(tmp_path, {"app.js": 16 * 1024 * 1024})
    assert check.main([str(folder)]) == 1
    assert "TOO BIG" in capsys.readouterr().err


def test_the_limit_can_be_set(tmp_path):
    folder = _folder(tmp_path, {"app.js": 2 * 1024 * 1024})
    assert check.main([str(folder), "--limit-mb", "1"]) == 1
    assert check.main([str(folder), "--limit-mb", "3"]) == 0


def test_a_missing_or_empty_folder_is_an_error_not_a_pass(tmp_path):
    assert check.main([str(tmp_path / "nope")]) == 2
    assert check.main([str(tmp_path)]) == 2


@pytest.mark.parametrize("name", ["bhajan_icon", "chat_icon", "group_chat_icon"])
def test_the_menu_pictures_stay_small(name):
    """They were 230 to 460 KB each (640 px, 32-bit); at 384 px with a palette they are under 40."""
    assert (ASSETS / f"{name}.png").stat().st_size < 60_000
