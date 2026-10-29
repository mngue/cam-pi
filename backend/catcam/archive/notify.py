"""The "Cat on <camera>" notification jupiter sends after detection.

The Pi's own alert says something moved; this one says what, and it comes
from the one place that sees every camera. Same ntfy topic and the same
per-camera cooldown (`notification_cooldown`, 300 s by default) as the
Pi's, measured from the newest clip on that camera that already had a cat:
a cat that stays in frame across several clips is one notification, not
one per clip.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import httpx

from catcam.archive import alerts
from catcam.archive.config import ArchiveConfig
from catcam.archive.index import ArchiveIndex, epoch

logger = logging.getLogger(__name__)


def cat_detected(
    config: ArchiveConfig,
    index: ArchiveIndex,
    camera: dict[str, Any],
    cat_clip_ids: list[str],
    *,
    now: datetime,
    http: httpx.Client,
) -> bool:
    """Notify once for this run's cat clips on one camera, respecting the
    cooldown against the previous cat clip. Returns whether it posted."""
    if not cat_clip_ids or not config.ntfy_topic:
        return False
    camera_id = camera["id"]
    name = camera.get("name", camera_id)
    rows = [index.get(camera_id, rid) for rid in cat_clip_ids]
    rows = [r for r in rows if r is not None]
    if not rows:
        return False
    newest = max(rows, key=lambda r: r["ts"])
    # The newest cat clip on this camera *before* this run's batch.
    previous = index.conn.execute(
        "SELECT MAX(ts) FROM recordings WHERE camera_id = ? AND has_cat = 1 AND id NOT IN (%s)"
        % ",".join("?" * len(cat_clip_ids)),
        (camera_id, *cat_clip_ids),
    ).fetchone()[0]
    oldest_new = min(r["ts"] for r in rows)
    if previous is not None and oldest_new - int(previous) < config.notification_cooldown:
        logger.info("%s: cat clip within the cooldown of the previous one; not notifying", camera_id)
        return False
    when = datetime.fromisoformat(newest["timestamp"]).strftime("%H:%M")
    count = len(rows)
    message = f"Cat on {name} at {when}" + (f" ({count} clips)" if count > 1 else "")
    return alerts.send(config.ntfy_topic, f"Cat on {name}", message, http=http)
