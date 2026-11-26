"""One-off script to populate recordings.db from the on-disk recordings/ tree.

Run this once per Pi after deploying the SQLite index. After it finishes,
the running backend keeps the DB in sync incrementally (via _record /
RecordingAnalyzer / delete_recordings / _free_disk_space hooks).

Usage:
    cd backend
    uv run python scripts/index_recordings.py            # index everything missing
    uv run python scripts/index_recordings.py --rebuild  # wipe + reindex from scratch
    uv run python scripts/index_recordings.py --prune    # also delete DB rows whose dir is gone
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

# Allow `import catcam...` when invoked as `python scripts/index_recordings.py` from backend/
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from catcam.recordings import indexing, repository  # noqa: E402


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Index recordings/ into recordings.db")
    parser.add_argument(
        "--recordings-dir",
        type=Path,
        default=BACKEND_DIR / "recordings",
        help="Recordings directory to scan (default: backend/recordings)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=BACKEND_DIR / "recordings.db",
        help="SQLite path (default: backend/recordings.db)",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Delete all existing rows before indexing (re-derive everything from disk)",
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Delete DB rows whose recording directory no longer exists",
    )
    parser.add_argument(
        "--keep-detections-json",
        action="store_true",
        help="Do not delete detections.json files after parsing them into the DB",
    )
    parser.add_argument(
        "--progress-every",
        type=int,
        default=500,
        help="Print progress every N recordings (default: 500)",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()

    if not args.recordings_dir.is_dir():
        print(f"error: recordings dir {args.recordings_dir} does not exist", file=sys.stderr)
        return 1

    repository.init_db(args.db)

    if args.rebuild:
        print("Rebuilding: wiping existing recording rows...")
        # `saved` is user intent, not derivable from disk; carry it across.
        saved_ids = repository.saved_ids()
        # So is the upload queue: without it every clip would be re-checked
        # with jupiter and none could be cleaned up until then.
        upload_marks = repository.upload_marks()
        with repository._lock:  # type: ignore[attr-defined]
            conn = repository._require_conn()  # type: ignore[attr-defined]
            conn.execute("DELETE FROM recordings")

    rec_dirs = sorted(
        d for d in args.recordings_dir.iterdir()
        if d.is_dir() and (d / "video.mp4").exists()
    )
    total = len(rec_dirs)
    print(f"Found {total} recording directories under {args.recordings_dir}")

    started = time.monotonic()
    indexed = 0
    detections_parsed = 0
    detections_deleted = 0
    errors = 0

    for i, rec_dir in enumerate(rec_dirs, start=1):
        try:
            had_json = indexing.index_recording_dir(rec_dir)
            indexed += 1
            if had_json:
                detections_parsed += 1
                if not args.keep_detections_json:
                    try:
                        (rec_dir / "detections.json").unlink()
                        detections_deleted += 1
                    except OSError as exc:
                        print(f"  warning: could not delete {rec_dir / 'detections.json'}: {exc}", file=sys.stderr)
        except Exception as exc:
            errors += 1
            print(f"  error indexing {rec_dir.name}: {exc}", file=sys.stderr)

        if args.progress_every and i % args.progress_every == 0:
            elapsed = time.monotonic() - started
            rate = i / elapsed if elapsed > 0 else 0
            print(f"  ...{i}/{total} indexed ({rate:.0f} dirs/s)")

    if args.rebuild:
        restored = sum(repository.set_saved(rec_id, True) for rec_id in saved_ids)
        print(f"Restored saved flag on {restored}/{len(saved_ids)} recordings")
        for rec_id, (at, result) in upload_marks.items():
            repository.mark_uploaded(rec_id, result, at)
        print(f"Restored upload state on {len(upload_marks)} recordings")

    pruned = 0
    if args.prune:
        print("Pruning DB rows whose directories are gone...")
        on_disk = {d.name for d in rec_dirs}
        with repository._lock:  # type: ignore[attr-defined]
            conn = repository._require_conn()  # type: ignore[attr-defined]
            rows = conn.execute("SELECT id FROM recordings").fetchall()
            stale = [r["id"] for r in rows if r["id"] not in on_disk]
        if stale:
            repository.delete_recordings(stale)
            pruned = len(stale)

    elapsed = time.monotonic() - started
    print()
    print(f"Done in {elapsed:.1f}s:")
    print(f"  indexed:            {indexed}/{total}")
    print(f"  detections parsed:  {detections_parsed}")
    if not args.keep_detections_json:
        print(f"  detections.json deleted: {detections_deleted}")
    if args.prune:
        print(f"  stale rows pruned:  {pruned}")
    if errors:
        print(f"  errors:             {errors}")

    repository.close_db()
    return 0


if __name__ == "__main__":
    sys.exit(main())
