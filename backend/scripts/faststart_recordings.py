"""One-off script to move the moov atom to the front of existing recordings.

Recordings written before the faststart fix carry their moov atom (the frame
index) after the media data, so a player must download the whole file before it
can decode a single frame. This remuxes them in place with `-movflags
+faststart`. Streams are copied, so there is no re-encode and no quality loss.

Files that already have moov before mdat are skipped, making this safe to
re-run and cheap on a mostly-converted tree.

Usage:
    cd backend
    uv run python scripts/faststart_recordings.py           # convert what needs it
    uv run python scripts/faststart_recordings.py --dry-run # just report
"""

from __future__ import annotations

import argparse
import struct
import subprocess
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _needs_faststart(path: Path) -> bool:
    """True if the file's moov atom sits after its mdat atom."""
    size = path.stat().st_size
    offset = 0
    with path.open("rb") as file:
        while offset < size:
            file.seek(offset)
            header = file.read(8)
            if len(header) < 8:
                return False
            atom_size = struct.unpack(">I", header[:4])[0]
            atom_type = header[4:8]
            if atom_size == 1:
                atom_size = struct.unpack(">Q", file.read(8))[0]
            if atom_size == 0:
                return atom_type != b"moov"
            if atom_type == b"moov":
                return False
            if atom_type == b"mdat":
                return True
            offset += atom_size
    return False


def _convert(path: Path) -> None:
    output = path.with_suffix(".faststart.mp4")
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(path),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(output),
            ],
            check=True,
        )
        output.replace(path)
    finally:
        try:
            output.unlink()
        except FileNotFoundError:
            pass


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rewrite recordings with moov at the front")
    parser.add_argument(
        "--recordings-dir",
        type=Path,
        default=BACKEND_DIR / "recordings",
        help="Recordings directory to scan (default: backend/recordings)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report which recordings need conversion without rewriting them",
    )
    parser.add_argument(
        "--progress-every",
        type=int,
        default=25,
        help="Print progress every N converted recordings (default: 25)",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()

    if not args.recordings_dir.is_dir():
        print(f"error: recordings dir {args.recordings_dir} does not exist", file=sys.stderr)
        return 1

    videos = sorted(
        d / "video.mp4"
        for d in args.recordings_dir.iterdir()
        if d.is_dir() and (d / "video.mp4").exists()
    )
    print(f"Found {len(videos)} recordings under {args.recordings_dir}")

    started = time.monotonic()
    converted = 0
    skipped = 0
    errors = 0

    for video in videos:
        try:
            if not _needs_faststart(video):
                skipped += 1
                continue
            if args.dry_run:
                print(f"  would convert {video.parent.name}")
                converted += 1
                continue
            _convert(video)
            converted += 1
        except Exception as exc:
            errors += 1
            print(f"  error converting {video.parent.name}: {exc}", file=sys.stderr)

        if args.progress_every and converted and converted % args.progress_every == 0:
            print(f"  ...{converted} converted")

    elapsed = time.monotonic() - started
    print()
    print(f"Done in {elapsed:.1f}s:")
    print(f"  converted:      {converted}")
    print(f"  already ok:     {skipped}")
    if errors:
        print(f"  errors:         {errors}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
