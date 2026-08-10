# Smart thumbnails for recordings

GitHub issue: [#43](https://github.com/mngue/cam-pi/issues/43)
Date: 2026-08-10

## Problem

`thumbnail.jpg` for each recording is the motion **trigger** frame — the frame that
crossed the motion threshold. That frame is often the worst one in the clip: the
subject is entering the frame, half-cropped, or motion-blurred. Sometimes the
trigger is a shadow or a branch and the thumbnail shows nothing at all.

Meanwhile `_analyze_recording()` already samples 10 evenly-spaced frames from the
saved MP4, runs the cat/person detector over them, and stores per-frame
detections with confidence and bounding boxes. The information needed to pick a
better thumbnail is already computed and thrown away.

## Goal

After analysis completes, promote the most representative sampled frame to be the
recording's thumbnail. Recording-list previews become sharper and more likely to
show the actual subject.

## Decisions

| Decision | Choice | Why |
| --- | --- | --- |
| Storage | Overwrite `thumbnail.jpg` in place | No API, DB schema, or frontend change. The list simply starts showing better images. |
| Selection | Best cat/person detection; else sharpest frame | A soft cat beats a crisp empty driveway, but a crisp empty driveway beats a blurry one. |
| Image | Clean frame, no boxes | Boxes and labels are noisy at list-card size. The annotated copy already exists in `frames/` for the detail view. |
| Backfill of existing recordings | Out of scope | Can be added later as a standalone script; new recordings improve immediately. |

## Architecture

### New module: `backend/catcam/recordings/thumbnails.py`

Pure functions, no camera, no filesystem, no detector dependency:

```python
SUBJECT_CLASSES = frozenset({"cat", "person"})

def score_detections(detections) -> float
def sharpness(bgr_frame) -> float
def pick_best(candidates) -> Candidate | None
```

`Candidate` carries the clean JPEG bytes, the subject score, and the sharpness for
one sampled frame.

`machine.py` is already large and owns the state machine, recording orchestration,
disk policy, and analysis. Ranking logic lives in its own module so it can be
tested without a video file, a camera, or the detection models, and so `machine.py`
does not grow further.

### Changed: `_analyze_recording()` in `backend/catcam/state/machine.py`

Remains the orchestrator; gains no inline ranking logic. It already decodes each
sampled frame, so per frame it accumulates a `Candidate` (clean JPEG bytes,
detections, sharpness) in addition to its existing work. After the sampling loop
it calls `pick_best()` and, on a winner, writes those clean bytes over
`rec_dir/thumbnail.jpg`.

### Changed: `backend/catcam/api/routes/recordings.py`

Add `Cache-Control: no-cache` to the thumbnail route.

## Ranking rule

For each sampled frame:

- **Subject score** = `max(confidence * sqrt(box_w * box_h))` over detections whose
  class is in `SUBJECT_CLASSES`. That constant already exists in
  `catcam/monitoring/detection.py` as `{"person", "cat"}`, and the detector
  discards every other COCO class before returning, so this filter is defensive
  rather than load-bearing — the ranking module reuses the constant instead of
  defining a second copy. Boxes are stored normalized (0–1), so `sqrt` of the
  area keeps a distant but confident subject from collapsing to approximately
  zero.
- **Sharpness** = variance of the Laplacian of the grayscale frame.

Then:

1. If any frame has subject score > 0, the highest score wins; ties break by
   higher sharpness.
2. Otherwise the sharpest frame wins.
3. If there are no candidates at all — detection models missing, video
   unreadable, or no frame decoded — nothing is promoted and the existing trigger
   frame stays.

Step 3 means the feature degrades to today's behavior rather than to a broken
thumbnail.

## Edge cases

**Stale `has_thumbnail`.** The DB flag is set at `insert_recording()` time from
whether the trigger wrote a file. A clip that triggered without a thumbnail frame
but later gets one promoted would keep `has_thumbnail = 0`. Promotion therefore
also updates the flag to true via the recordings repository.

**Browser cache.** The thumbnail URL is stable but its bytes now change a few
seconds after the recording first appears in the list. `FileResponse` emits an
ETag, but the route sends no `Cache-Control`, so browsers apply heuristic freshness
and can pin the blurry version indefinitely. `Cache-Control: no-cache` forces
revalidation on each load; it does not prevent storing, so the 304 path still
avoids re-sending bytes.

**Timing.** Analysis already runs in a background daemon thread after the state
transition, so promotion adds no latency to recording or to the return to
MONITORING. The visible effect is that a thumbnail may improve a few seconds after
the clip appears.

**Cost.** Sharpness is one Laplacian per sampled frame over frames that are already
decoded in memory — negligible next to the detector pass that runs on the same
frames.

## Testing

Unit tests for the ranking rule, using constructed candidates:

- a frame with a subject beats a sharper frame with none
- a large confident box beats a small confident one
- equal subject scores break toward the sharper frame
- a non-subject class (e.g. `dog`) does not count as a subject, guarding the
  filter even though the detector never emits one today
- all-empty candidate set falls back to the sharpest
- empty input returns `None`

Integration tests for `_analyze_recording()` with a stub detector:

- a detected subject replaces the trigger `thumbnail.jpg` with the clean frame
- no detections anywhere still promotes the sharpest sampled frame
- an unreadable video leaves the trigger `thumbnail.jpg` byte-identical

## Out of scope

- Backfilling thumbnails for recordings already on disk.
- Any frontend change; the recording list keeps using the same endpoint.
- Changing what the detail view shows (annotated `frames/` output is untouched).
