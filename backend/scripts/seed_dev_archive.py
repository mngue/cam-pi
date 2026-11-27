"""Seed a fake archive for `make dev-server`: synthetic clips, drawn
thumbnails and detection rows, so the UI can be developed against jupiter's
server with no footage anywhere. The real cameras' URLs are copied from
backend/config.json when it has any, so the relayed routes (live view,
settings, snapshot) reach the Pis.

Usage, from backend/:
    uv run python scripts/seed_dev_archive.py .dev-archive [--clips N] [--fresh]

Idempotent: an existing archive is left alone unless --fresh.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from catcam.archive.index import ArchiveIndex  # noqa: E402
from catcam.archive.layout import META_NAME, THUMBNAIL_NAME, VIDEO_NAME, atomic_write_json, index_row, meta  # noqa: E402

DEFAULT_CAMERAS = [
    {"id": "venus", "name": "Venus", "url": "http://venus:8000"},
    {"id": "pi4cam", "name": "Pi4 Cam", "url": "http://pi4cam:8000"},
]


def _real_cameras() -> list[dict]:
    try:
        document = json.loads((BACKEND_DIR / "config.json").read_text())
    except (OSError, ValueError):
        return DEFAULT_CAMERAS
    cameras = [c for c in document.get("cameras", []) if isinstance(c, dict) and c.get("url") and c.get("id")]
    return cameras or DEFAULT_CAMERAS


def _frame(w: int, h: int, label: str, subject: str | None):
    import cv2
    import numpy as np

    img = np.full((h, w, 3), (70, 60, 50), dtype=np.uint8)
    cv2.rectangle(img, (0, h * 2 // 3), (w, h), (40, 90, 60), -1)  # a lawn
    if subject == "cat":
        cv2.ellipse(img, (w // 2, h * 2 // 3), (w // 8, h // 12), 0, 0, 360, (200, 200, 210), -1)
    elif subject == "person":
        cv2.rectangle(img, (w // 2 - w // 20, h // 4), (w // 2 + w // 20, h * 2 // 3), (150, 120, 200), -1)
    cv2.putText(img, label, (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
    return img


def _write_clip(clip_dir: Path, when: datetime, subject: str | None, rng: random.Random) -> int:
    import cv2

    clip_dir.mkdir(parents=True, exist_ok=True)
    w, h = 640, 360
    writer = cv2.VideoWriter(str(clip_dir / VIDEO_NAME), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (w, h))
    try:
        for i in range(30):
            writer.write(_frame(w, h, f"{when:%H:%M:%S} +{i / 10:.1f}s", subject if 5 <= i <= 25 else None))
    finally:
        writer.release()
    ok, buf = cv2.imencode(".jpg", cv2.resize(_frame(w, h, f"{when:%H:%M}", subject), (320, 180)))
    (clip_dir / THUMBNAIL_NAME).write_bytes(bytes(buf))
    frames = []
    if subject:
        frames_dir = clip_dir / "frames"
        frames_dir.mkdir(exist_ok=True)
        for idx in (9, 15, 21):
            ok, buf = cv2.imencode(".jpg", _frame(w, h, f"frame {idx}", subject))
            (frames_dir / f"{idx:05d}.jpg").write_bytes(bytes(buf))
            frames.append({
                "frame_index": idx, "timestamp_sec": idx / 10.0, "thumbnail": f"{idx:05d}.jpg",
                "detections": [{"class": subject, "confidence": round(rng.uniform(0.55, 0.95), 2),
                                "box": {"x": 0.4, "y": 0.3, "w": 0.2, "h": 0.4}}],
            })
    return sum(p.stat().st_size for p in clip_dir.rglob("*") if p.is_file()), frames


def seed(data_dir: Path, clips: int, fresh: bool) -> None:
    if fresh and data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    cameras = _real_cameras()
    config = data_dir / "config.json"
    if not config.exists():
        config.write_text(json.dumps({"cameras": cameras, "archive": {"max_age_days": 14}, "settings": {}}, indent=2))
    if (data_dir / "archive.db").exists():
        print(f"{data_dir} already seeded; use --fresh to redo it")
        return
    rng = random.Random(7)
    now = datetime.now().astimezone().replace(microsecond=0)
    with ArchiveIndex(data_dir / "archive.db") as index:
        for camera in cameras:
            for n in range(clips):
                when = now - timedelta(minutes=rng.randint(20, 60) * (n + 1))
                rid = when.strftime("%Y-%m-%d_%H-%M-%S")
                subject = rng.choice(["cat", "cat", "person", None])
                clip_dir = data_dir / "clips" / camera["id"] / rid
                size, frames = _write_clip(clip_dir, when, subject, rng)
                row = {"id": rid, "timestamp": when.isoformat(timespec="seconds"), "saved": n == 2,
                       "analyzed": True, "has_cat": subject == "cat", "has_human": subject == "person"}
                archived = when.isoformat(timespec="seconds")
                atomic_write_json(clip_dir / META_NAME, meta(camera["id"], row, archived))
                index.insert_unless_pruned(index_row(camera["id"], row, size=size, archived_at=archived, seen_at=archived))
                index.record_analysis(camera["id"], rid, has_cat=row["has_cat"], has_human=row["has_human"],
                                      analyzed_at=archived, analyzed_by="jupiter", frames=frames)
            index.record_success(camera["id"], now.isoformat(timespec="seconds"))
    print(f"seeded {clips} clip(s) for {', '.join(c['id'] for c in cameras)} in {data_dir}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("data_dir", type=Path)
    parser.add_argument("--clips", type=int, default=12, help="clips per camera (default 12)")
    parser.add_argument("--fresh", action="store_true", help="delete and reseed")
    args = parser.parse_args()
    seed(args.data_dir, args.clips, args.fresh)
    return 0


if __name__ == "__main__":
    sys.exit(main())
