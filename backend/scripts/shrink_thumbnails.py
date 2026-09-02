"""One-off script to generate the small thumbnail copies the list is served.

The recordings list paints thumbnails into an 80px-wide box, but `thumbnail.jpg`
is a full-resolution frame — around 1920px wide. Recordings written before
`thumbnail_sm.jpg` existed still have only the full-size file, and the thumbnail
route falls back to it, so an old page of 20 recordings ships several megabytes
to draw twenty postage stamps. This writes the missing derivatives.

`thumbnail.jpg` is never modified: promotion ranks it on Laplacian variance,
which is scale-dependent, so downscaling it in place would change how the
trigger frame competes for its own slot.

Recordings that already have a small copy are skipped, making this safe to
re-run and cheap on a mostly-converted tree.

Usage:
    cd backend
    uv run python scripts/shrink_thumbnails.py           # write what is missing
    uv run python scripts/shrink_thumbnails.py --dry-run # just report
    uv run python scripts/shrink_thumbnails.py --force   # rewrite every copy
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from catcam.recordings.thumbnails import (  # noqa: E402
    SMALL_THUMBNAIL_NAME,
    write_small_thumbnail,
)

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _human(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Write the downscaled thumbnail copies the recordings list is served"
    )
    parser.add_argument(
        "--recordings-dir",
        type=Path,
        default=BACKEND_DIR / "recordings",
        help="Recordings directory to scan (default: backend/recordings)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report which recordings need a small thumbnail without writing one",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Rewrite the small thumbnail even where one already exists",
    )
    parser.add_argument(
        "--progress-every",
        type=int,
        default=25,
        help="Print progress every N written thumbnails (default: 25)",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()

    if not args.recordings_dir.is_dir():
        print(f"error: recordings dir {args.recordings_dir} does not exist", file=sys.stderr)
        return 1

    full_thumbnails = sorted(
        d / "thumbnail.jpg"
        for d in args.recordings_dir.iterdir()
        if d.is_dir() and (d / "thumbnail.jpg").exists()
    )
    print(f"Found {len(full_thumbnails)} thumbnails under {args.recordings_dir}")

    started = time.monotonic()
    written = 0
    skipped = 0
    unreadable = 0
    errors = 0
    bytes_before = 0
    bytes_after = 0

    for full in full_thumbnails:
        small = full.parent / SMALL_THUMBNAIL_NAME
        try:
            if small.exists() and not args.force:
                skipped += 1
                continue
            if args.dry_run:
                print(f"  would shrink {full.parent.name}")
                written += 1
                continue
            if not write_small_thumbnail(full.read_bytes(), small):
                unreadable += 1
                print(f"  skipped {full.parent.name}: thumbnail did not decode", file=sys.stderr)
                continue
            bytes_before += full.stat().st_size
            bytes_after += small.stat().st_size
            written += 1
        except Exception as exc:
            errors += 1
            print(f"  error shrinking {full.parent.name}: {exc}", file=sys.stderr)

        if args.progress_every and written and written % args.progress_every == 0:
            print(f"  ...{written} written")

    elapsed = time.monotonic() - started
    print()
    print(f"Done in {elapsed:.1f}s:")
    print(f"  written:        {written}")
    print(f"  already ok:     {skipped}")
    if unreadable:
        print(f"  undecodable:    {unreadable}")
    if errors:
        print(f"  errors:         {errors}")
    if bytes_before:
        print(
            f"  list payload:   {_human(bytes_before)} -> {_human(bytes_after)} "
            f"({bytes_before / max(bytes_after, 1):.0f}x smaller)"
        )
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
