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
| Storage | Overwrite `thumbnail.jpg` in place, atomically | No API or DB schema change. The write goes to `thumbnail.jpg.tmp` in the same directory and is `os.replace()`d into place so a concurrent GET never sees a truncated JPEG. |
| Selection | Best cat/person detection; else sharpest frame, with the existing trigger thumbnail competing as a candidate | A soft cat beats a crisp empty driveway, but a crisp empty driveway beats a blurry one — and promotion can never leave the recording with a worse thumbnail than it started with. |
| Image | Clean frame, no boxes | Boxes and labels are noisy at list-card size. The annotated copy already exists in `frames/` for the detail view. |
| Backfill of existing recordings | Out of scope | Can be added later as a standalone script; new recordings improve immediately. |

## Architecture

### New module: `backend/catcam/recordings/thumbnails.py`

Pure functions, no camera, no filesystem, no detector dependency:

```python
SUBJECT_CLASSES = frozenset({"cat", "person"})

def score_detections(detections) -> float
def sharpness(bgr_frame) -> float
def trigger_candidate(jpeg: bytes) -> Candidate | None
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
it decodes the existing `rec_dir/thumbnail.jpg` into an extra candidate via
`trigger_candidate()`, calls `pick_best()`, and — only when the winner is a
sampled frame — writes those clean bytes to `rec_dir/thumbnail.jpg.tmp` and
`os.replace()`s it over `thumbnail.jpg`.

### Changed: `backend/catcam/api/routes/recordings.py`

Add `Cache-Control: no-cache` to the thumbnail route.

### Changed: `frontend/src/api/mediaUrls.ts` and `RecordingList.tsx`

`recordingThumbnailUrl()` takes the recording's `analyzed` flag and appends
`?v=0` or `?v=1`. `Cache-Control: no-cache` only makes the browser revalidate on
a *new* request; an already-rendered `<img>` with an unchanged `src` is never
re-requested, so a list left open across the 30s poll would keep showing the
trigger frame until a reload. Keying the query param on `analyzed` flips the
`src` exactly once, when the promotion has landed.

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

The existing `thumbnail.jpg` joins the pool as one more candidate, decoded with
`cv2.imdecode` and scored on sharpness with a subject score of 0.0 — the
detector is deliberately *not* re-run on it, since the whole point of the
feature is that a trigger frame with a subject in it is the rare case.

Then:

1. If any frame has subject score > 0, the highest score wins; ties break by
   higher sharpness.
2. Otherwise the sharpest frame wins.
3. If there are no candidates at all — detection models missing, video
   unreadable, or no frame decoded — nothing is promoted and the existing trigger
   frame stays.
4. If the trigger candidate wins, nothing is written at all.

Steps 3 and 4 mean the feature degrades to today's behavior rather than to a
broken or worse thumbnail: promotion is strictly an improvement, because the
incumbent only loses to a frame that genuinely ranks higher.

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
avoids re-sending bytes. That covers a fresh load, but not a tab that is already
open — hence the `?v=` param keyed on `analyzed`.

**Concurrent reads.** The thumbnail route may be serving the file at the moment
promotion writes it. A plain `write_bytes()` truncates first, so a request landing
mid-write returns a truncated JPEG that the browser then caches as a broken image
for the life of the tab. The write therefore goes to `thumbnail.jpg.tmp` in the
same directory followed by `os.replace()`, which is atomic on the same filesystem.
Keeping the temp file inside the recording directory also preserves the property
that a recording purged mid-analysis is not resurrected: the temp write simply
fails, and the failure is swallowed by the existing guard so analysis still
persists.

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
- a trigger thumbnail sharper than every sample survives when nothing has a
  subject, but still loses to a sampled frame that has one
- a missing or undecodable trigger thumbnail does not block promotion
- the write goes through a temp file in the recording directory plus
  `os.replace()`, and a failing replace leaves the previous thumbnail intact
  with no temp file left behind

## Out of scope

- Backfilling thumbnails for recordings already on disk.
- Changing what the detail view shows (annotated `frames/` output is untouched).
