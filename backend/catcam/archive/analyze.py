"""Subject detection over clips the archive holds.

The same analysis a Pi runs after a recording (catcam.recordings.analyzer),
done on jupiter instead: ten evenly spaced frames through the YOLO detector,
annotated frames for the hits, the best frame promoted to the thumbnail,
and the detections written to archive.db. jupiter measured 48 ms a frame
for this against ~600 ms on a Pi 4, so the Pis can turn inference off.

Reuses the detector and the thumbnail ranking unchanged. Does not reuse
catcam.recordings.analyzer, which writes the Pi's own recordings.db
through module globals; this one writes the archive index and never
touches the camera stack.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import onnxruntime as ort

from catcam.archive.config import ArchiveConfig
from catcam.archive.index import ArchiveIndex
from catcam.archive.layout import DETECTIONS_NAME, META_NAME, THUMBNAIL_NAME
from catcam.monitoring.detection import SubjectDetector, _OnnxBackend
from catcam.recordings.storage import directory_size
from catcam.recordings.thumbnails import (
    TRIGGER_FRAME_INDEX,
    Candidate,
    pick_best,
    score_detections,
    sharpness,
    trigger_candidate,
    write_small_thumbnail,
)

logger = logging.getLogger(__name__)

NUM_SAMPLES = 10


class ArchiveOnnxBackend(_OnnxBackend):
    """The CPU backend with a model path of our choosing and a thread cap.

    _OnnxBackend pins MODEL_PATH to the code's models/ dir and builds the
    session with default options, which would let a run take every core
    from Plex. Its __init__ is bypassed on purpose.
    """

    def __init__(self, model_path: Path, *, threads: int = 2):
        if not model_path.exists():
            raise FileNotFoundError(f"YOLO model not found at {model_path}")
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        self.session = ort.InferenceSession(
            str(model_path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.input_name = self.session.get_inputs()[0].name


def build_detector(config: ArchiveConfig) -> SubjectDetector:
    """The archive's detector. Never detection.get_detector(), which reads
    the Pi's settings for its threshold."""
    backend = ArchiveOnnxBackend(config.model_path, threads=config.detection_threads)
    return SubjectDetector(confidence_threshold=config.detection_confidence, backend=backend)


def inference_available(config: ArchiveConfig) -> bool:
    return config.model_path.exists()


class AnalysisResult:
    def __init__(self) -> None:
        self.has_cat = False
        self.has_human = False
        self.frames_with_hits = 0
        self.thumbnail_promoted = False
        self.error: str | None = None


def _atomic_write(path: Path, data: bytes) -> None:
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    os.replace(part, path)


THUMBNAIL_WIDTH = 320


def _at_thumbnail_scale(bgr: Any) -> Any:
    """The frame as write_small_thumbnail will store it, for a fair
    sharpness comparison against the stored trigger thumbnail."""
    h, w = bgr.shape[:2]
    if w <= THUMBNAIL_WIDTH:
        return bgr
    new_h = max(1, round(h * THUMBNAIL_WIDTH / w))
    return cv2.resize(bgr, (THUMBNAIL_WIDTH, new_h), interpolation=cv2.INTER_AREA)


def _sample_indices(total_frames: int) -> list[int]:
    # A short clip maps several samples onto one index; detection_frames is
    # keyed on (camera_id, id, frame_index), so duplicates must go.
    return sorted({int(i * total_frames / NUM_SAMPLES) for i in range(NUM_SAMPLES)})


def analyze_clip(
    clip_dir: Path,
    camera_id: str,
    rid: str,
    *,
    index: ArchiveIndex,
    detector: Any,
    now: datetime,
) -> AnalysisResult:
    """Analyze one stored clip and persist the result. Never raises for a
    bad clip: it is marked analyzed with no detections and the error is
    reported, so the next run doesn't retry it forever."""
    result = AnalysisResult()
    video_path = clip_dir / "video.mp4"
    frames_dir = clip_dir / "frames"
    detection_frames: list[dict[str, Any]] = []
    candidates: list[Candidate] = []

    cap = cv2.VideoCapture(str(video_path))
    try:
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) if cap.isOpened() else 0
        fps = cap.get(cv2.CAP_PROP_FPS) or 10.0
        if total_frames <= 0:
            result.error = "no decodable frames"
        else:
            for frame_idx in _sample_indices(total_frames):
                cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
                ok, bgr = cap.read()
                if not ok:
                    continue
                ok, buf = cv2.imencode(".jpg", bgr)
                if not ok:
                    continue
                frame_bytes = bytes(buf)
                dets = detector.detect(frame_bytes)
                try:
                    candidates.append(
                        Candidate(
                            frame_index=frame_idx,
                            jpeg=frame_bytes,
                            subject_score=score_detections(dets),
                            # Scored at the thumbnail's own scale, not the
                            # full frame's: Laplacian variance falls ~2.5x
                            # when a frame is area-downscaled to 320 px, so
                            # a full-res sample would beat the trigger on
                            # every empty clip.
                            sharpness=sharpness(_at_thumbnail_scale(bgr)),
                        )
                    )
                except Exception:
                    logger.exception("%s/%s: could not score frame %d", camera_id, rid, frame_idx)
                if not dets:
                    continue
                for d in dets:
                    if d.class_name == "person":
                        result.has_human = True
                    if d.class_name == "cat":
                        result.has_cat = True
                annotated = detector.annotate(frame_bytes, dets)
                name = f"{frame_idx:05d}.jpg"
                frames_dir.mkdir(exist_ok=True)
                _atomic_write(frames_dir / name, annotated)
                result.frames_with_hits += 1
                detection_frames.append(
                    {
                        "frame_index": frame_idx,
                        "timestamp_sec": round(frame_idx / fps, 1),
                        "thumbnail": name,
                        "detections": [
                            {
                                "class": d.class_name,
                                "confidence": round(d.confidence, 3),
                                "box": {
                                    "x": round(d.x, 4),
                                    "y": round(d.y, 4),
                                    "w": round(d.w, 4),
                                    "h": round(d.h, 4),
                                },
                            }
                            for d in dets
                        ],
                    }
                )
    except cv2.error as exc:
        # The clip itself is bad: mark it analyzed with the error so it isn't
        # retried every run; --force can revisit it.
        result.error = f"cv2: {exc}"
        logger.warning("%s/%s: analysis failed: %s", camera_id, rid, result.error)
    finally:
        cap.release()
    # Anything else (a detector failure, ENOSPC, a DB lock) is transient and
    # propagates: the batch logs it and the clip stays analyzed = 0 for the
    # next run.

    # Thumbnail promotion. jupiter holds only the small thumbnail (the node
    # API doesn't expose the full one), so the trigger frame competes from
    # it and the promoted frame is written there too. Both sides are then
    # compared at the same scale.
    if result.error is None:
        try:
            thumb_path = clip_dir / THUMBNAIL_NAME
            try:
                existing = trigger_candidate(thumb_path.read_bytes())
            except FileNotFoundError:
                existing = None
            if existing is not None:
                candidates.append(existing)
            best = pick_best(candidates)
            if best is not None and best.frame_index != TRIGGER_FRAME_INDEX:
                if write_small_thumbnail(best.jpeg, thumb_path):
                    result.thumbnail_promoted = True
                    logger.info(
                        "%s/%s: promoted frame %d (subject=%.3f sharpness=%.1f)",
                        camera_id, rid, best.frame_index, best.subject_score, best.sharpness,
                    )
        except Exception:
            logger.exception("%s/%s: could not promote a thumbnail", camera_id, rid)

    analyzed_at = now.isoformat(timespec="seconds")
    index.record_analysis(
        camera_id,
        rid,
        has_cat=result.has_cat,
        has_human=result.has_human,
        analyzed_at=analyzed_at,
        analyzed_by="jupiter",
        frames=detection_frames,
    )
    index.update_size(camera_id, rid, directory_size(clip_dir))
    _write_json(clip_dir / DETECTIONS_NAME, {
        "has_human": result.has_human,
        "has_cat": result.has_cat,
        "analyzed_at": analyzed_at,
        "analyzed_by": "jupiter",
        "frames": detection_frames,
    })
    _refresh_meta(clip_dir, has_cat=result.has_cat, has_human=result.has_human, analyzed_at=analyzed_at)
    logger.info(
        "%s/%s: cat=%s person=%s (%d frame(s) with detections)%s",
        camera_id, rid, result.has_cat, result.has_human, result.frames_with_hits,
        f" [{result.error}]" if result.error else "",
    )
    return result


def _write_json(path: Path, payload: Any) -> None:
    _atomic_write(path, json.dumps(payload, indent=2, sort_keys=True).encode())


def _refresh_meta(clip_dir: Path, **fields: Any) -> None:
    path = clip_dir / META_NAME
    try:
        meta = json.loads(path.read_text())
        if not isinstance(meta, dict):
            meta = {}
    except (FileNotFoundError, ValueError):
        meta = {}
    meta.update(fields, analyzed=True, analyzed_by="jupiter")
    _write_json(path, meta)


def migrate_json(clips_dir: Path, index: ArchiveIndex) -> int:
    """Fill the detection tables from the detections.json files the old pull
    copied before phase 3. Idempotent: only clips with no rows. Returns
    how many were migrated."""
    migrated = 0
    rows = index.conn.execute(
        "SELECT camera_id, id, analyzed_at, has_cat, has_human FROM recordings "
        "WHERE analyzed = 1 AND analyzed_by IS NULL"
    ).fetchall()
    for row in rows:
        camera_id, rid = row["camera_id"], row["id"]
        if index.has_detection_rows(camera_id, rid):
            continue
        path = clips_dir / camera_id / rid / DETECTIONS_NAME
        try:
            payload = json.loads(path.read_text())
            frames = payload.get("frames", [])
            if not isinstance(frames, list):
                raise ValueError("frames is not a list")
        except FileNotFoundError:
            # Analyzed on the node but no detections.json was ever copied
            # (a node 404 on the fetch). Record it as node-analyzed with no
            # frames so it isn't re-scanned every run; the row's flags stand.
            index.record_analysis(
                camera_id, rid, has_cat=bool(row["has_cat"]), has_human=bool(row["has_human"]),
                analyzed_at=str(row["analyzed_at"] or ""), analyzed_by="node", frames=[],
            )
            migrated += 1
            continue
        except ValueError as exc:
            logger.warning("%s/%s: unreadable detections.json, skipping: %s", camera_id, rid, exc)
            continue
        index.record_analysis(
            camera_id,
            rid,
            has_cat=bool(payload.get("has_cat")),
            has_human=bool(payload.get("has_human")),
            analyzed_at=str(payload.get("analyzed_at") or row["analyzed_at"] or ""),
            # A detections.json jupiter wrote (then lost the row for, via a
            # reconcile) says so; the Pi's never carries the key.
            analyzed_by="jupiter" if payload.get("analyzed_by") == "jupiter" else "node",
            frames=frames,
        )
        migrated += 1
    if migrated:
        logger.info("migrated detections for %d clip(s) from detections.json", migrated)
    return migrated
