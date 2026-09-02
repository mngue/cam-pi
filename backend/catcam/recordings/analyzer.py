"""Post-recording analysis: scan the saved clip and persist detection results.

A finished recording is analyzed in the background to:
- run the subject detector over 10 evenly-spaced frames,
- persist per-frame detections and the human/cat flags to the recordings DB,
- promote the most representative frame to the thumbnail,
- refresh the stored size now that frames/*.jpg have been written.

Kept out of the state machine so the pipeline is a single, independently
testable unit with no dependency on camera or state-transition logic.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path

import cv2

from catcam.monitoring.detection import get_detector
from catcam.recordings import repository as db
from catcam.recordings import storage
from catcam.recordings.thumbnails import (
    SMALL_THUMBNAIL_NAME,
    TRIGGER_FRAME_INDEX,
    Candidate,
    pick_best,
    score_detections,
    sharpness,
    trigger_candidate,
    write_small_thumbnail,
)

logger = logging.getLogger(__name__)


def _read_trigger_candidate(thumbnail_path: Path) -> Candidate | None:
    """Existing thumbnail as a ranking candidate; None if missing or unreadable."""
    try:
        return trigger_candidate(thumbnail_path.read_bytes())
    except FileNotFoundError:
        return None
    except Exception:
        logger.exception("Could not score the existing thumbnail at %s", thumbnail_path)
        return None


class RecordingAnalyzer:
    """Analyzes a finished recording directory (video + thumbnails + DB row)."""

    def analyze(self, rec_dir: Path):
        """Scan 10 evenly-spaced frames from the saved video and persist results to the DB."""
        video_path = rec_dir / "video.mp4"
        try:
            detector = get_detector()
        except FileNotFoundError:
            logger.warning(
                "Detection models not found; skipping analysis for %s. "
                "Run scripts/download_models.sh to enable detection.",
                rec_dir.name,
            )
            return

        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            logger.warning("Could not open %s for detection analysis", video_path)
            return

        try:
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            fps = cap.get(cv2.CAP_PROP_FPS) or 10.0
            if total_frames <= 0:
                logger.warning("No frames found in %s, skipping analysis", video_path)
                return

            num_samples = 10
            # A clip with fewer than num_samples frames maps several samples
            # onto the same index. detection_frames is keyed on
            # (recording_id, frame_index), so leaving duplicates in would fail
            # the whole update_analysis insert and lose the analysis entirely.
            indices = sorted(
                {int(i * total_frames / num_samples) for i in range(num_samples)}
            )

            frames_dir = rec_dir / "frames"

            detection_frames = []
            candidates: list[Candidate] = []
            has_human = False
            has_cat = False

            for frame_idx in indices:
                cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
                ret, bgr = cap.read()
                if not ret:
                    continue
                success, buf = cv2.imencode(".jpg", bgr)
                if not success:
                    continue
                frame_bytes = bytes(buf)

                dets = detector.detect(frame_bytes)

                # Every sampled frame is a thumbnail candidate, including ones
                # with no detections — a sharp empty frame still beats a blurry
                # one when the clip has no cat or person in it at all.
                #
                # Thumbnail selection is a nice-to-have bolted onto analysis:
                # scoring a frame must never cost the recording its detection
                # results, so a bad frame is dropped as a candidate and the loop
                # carries on.
                try:
                    candidates.append(
                        Candidate(
                            frame_index=frame_idx,
                            jpeg=frame_bytes,
                            subject_score=score_detections(dets),
                            sharpness=sharpness(bgr),
                        )
                    )
                except Exception:
                    logger.exception(
                        "Failed to score frame %d of %s as a thumbnail candidate",
                        frame_idx,
                        rec_dir.name,
                    )

                if not dets:
                    continue

                for d in dets:
                    if d.class_name == "person":
                        has_human = True
                    if d.class_name == "cat":
                        has_cat = True

                annotated = detector.annotate(frame_bytes, dets)
                thumb_name = f"{frame_idx:05d}.jpg"
                # Create frames/ directory lazily — only when we have detections to write
                frames_dir.mkdir(exist_ok=True)
                (frames_dir / thumb_name).write_bytes(annotated)

                timestamp_sec = round(frame_idx / fps, 1)
                detection_frames.append(
                    {
                        "frame_index": frame_idx,
                        "timestamp_sec": timestamp_sec,
                        "thumbnail": thumb_name,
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

            # A failed promotion degrades to "keep the existing trigger
            # thumbnail"; it must not skip the update_analysis/update_size calls
            # below, or the recording would lose analysis results it has already
            # written frames/*.jpg for.
            try:
                thumbnail_path = rec_dir / "thumbnail.jpg"
                existing = _read_trigger_candidate(thumbnail_path)
                if existing is not None:
                    candidates.append(existing)

                best = pick_best(candidates)
                if best is not None and best.frame_index != TRIGGER_FRAME_INDEX:
                    # Write beside the target and rename over it: GET
                    # /recordings/{id}/thumbnail may be reading this file right
                    # now, and a truncating write would hand that request a
                    # half-written JPEG. os.replace is atomic within a
                    # directory. It fails rather than recreating a recording
                    # directory that has been purged mid-analysis, which is why
                    # the temp file lives in the recording directory too.
                    tmp_path = rec_dir / "thumbnail.jpg.tmp"
                    try:
                        tmp_path.write_bytes(best.jpeg)
                        os.replace(tmp_path, thumbnail_path)
                    except Exception:
                        tmp_path.unlink(missing_ok=True)
                        raise
                    # The list is served the small copy, so a promotion that
                    # leaves it alone would pin the list to the trigger frame
                    # that was just replaced. If it cannot be rewritten, delete
                    # it: falling back to the full-size promoted thumbnail costs
                    # bytes, serving a stale one shows the wrong picture.
                    small_path = rec_dir / SMALL_THUMBNAIL_NAME
                    if not write_small_thumbnail(best.jpeg, small_path):
                        small_path.unlink(missing_ok=True)
                    db.set_has_thumbnail(rec_dir.name, True)
                    logger.info(
                        "Promoted frame %d as thumbnail for %s (subject=%.3f sharpness=%.1f)",
                        best.frame_index,
                        rec_dir.name,
                        best.subject_score,
                        best.sharpness,
                    )
                elif best is not None:
                    logger.info(
                        "Kept the trigger thumbnail for %s (sharpness=%.1f beat every sample)",
                        rec_dir.name,
                        best.sharpness,
                    )
            except Exception:
                logger.exception("Failed to promote a thumbnail for %s", rec_dir.name)

            db.update_analysis(
                rec_dir.name,
                has_human=has_human,
                has_cat=has_cat,
                analyzed_at=datetime.now().isoformat(timespec="seconds"),
                frames=detection_frames,
            )
            # Refresh size now that frames/*.jpg have been written.
            db.update_size(rec_dir.name, storage.directory_size(rec_dir))
            logger.info(
                "Detection analysis complete for %s: human=%s cat=%s (%d frame(s) with detections)",
                rec_dir.name,
                has_human,
                has_cat,
                len(detection_frames),
            )
        except Exception:
            logger.exception("Detection analysis failed for %s", rec_dir.name)
        finally:
            cap.release()
