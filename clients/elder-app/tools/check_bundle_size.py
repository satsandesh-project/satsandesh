"""Fail when the built elder app is too big for a phone on a weak network (Week 14).

    python tools/check_bundle_size.py <the built frontend folder> [--limit-mb 15]

The plan's budget is about 15 MB for everything a phone may have to download to open the app: the
pages, the scripts, the pictures. This adds up every file under the folder and exits 1 above the
limit, naming the biggest files so the cause is the first thing in the log.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

DEFAULT_LIMIT_MB = 15.0


def measure(folder: Path) -> tuple[int, list[tuple[int, Path]]]:
    """(total bytes, every file with its size, biggest first)."""
    files = [(path.stat().st_size, path) for path in folder.rglob("*") if path.is_file()]
    files.sort(key=lambda item: item[0], reverse=True)
    return sum(size for size, _ in files), files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--limit-mb", type=float, default=DEFAULT_LIMIT_MB)
    args = parser.parse_args(argv)

    if not args.folder.is_dir():
        print(f"not a folder: {args.folder}", file=sys.stderr)
        return 2
    total, files = measure(args.folder)
    if not files:
        print(
            f"nothing in {args.folder}: a build that made no files must not pass", file=sys.stderr
        )
        return 2
    limit = int(args.limit_mb * 1024 * 1024)
    megabytes = total / 1024 / 1024
    print(f"{args.folder}: {len(files)} files, {megabytes:.2f} MB (limit {args.limit_mb:g} MB)")
    for size, path in files[:5]:
        print(f"  {size / 1024:9.1f} KB  {path.relative_to(args.folder)}")
    if total > limit:
        print(f"TOO BIG by {(total - limit) / 1024 / 1024:.2f} MB", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
