"""ntfy alerts for an archive that keeps failing.

Two kinds, each at most once a day per cause:

- A camera that hasn't been archiving for alert_after_hours: unreachable,
  or not pushing (catcam.archive.maintain). Its alert time lives in
  archive.db's sync_state.
- A run that fails as a whole: a bad config, or an unexpected exception.
  Its alert time lives in alert-state.json beside the index, because a bad
  config is found before the index is opened and the alert would otherwise
  repeat on every timer run.

Same ntfy topic and message shape as the Pi's motion notifications, sent
through httpx so tests can fake the transport. Deliberately not importing
catcam.state.notifications: that package pulls in the camera stack.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from catcam.archive.index import ArchiveIndex

logger = logging.getLogger(__name__)

ALERT_INTERVAL_SECONDS = 86400


def send(topic: str, title: str, message: str, *, http: httpx.Client) -> bool:
    if not topic:
        return False
    try:
        response = http.post(
            f"https://ntfy.sh/{topic}",
            content=message.encode(),
            headers={"Title": title, "Tags": "warning"},
            timeout=5.0,
        )
        response.raise_for_status()
        return True
    except httpx.HTTPError as exc:
        logger.warning("Failed to send ntfy alert: %s", exc)
        return False


def camera_alerts(
    index: ArchiveIndex,
    *,
    topic: str,
    after_hours: int,
    now: datetime,
    http: httpx.Client,
    camera_ids: set[str] | None = None,
) -> int:
    """Alert for each configured camera whose failure streak is at least
    after_hours old."""
    sent = 0
    for state in index.due_alerts(now, after_hours, camera_ids=camera_ids):
        since = state["failing_since"]
        message = f"{state['camera_id']} isn't archiving since {since}: {state['last_error']}"
        if send(topic, "Archive: camera not archiving", message, http=http):
            sent += 1
        # Mark it even if the send failed: a broken ntfy shouldn't turn into
        # a retry storm, and the next day's attempt will try again.
        index.mark_alerted(state["camera_id"], now.isoformat(timespec="seconds"))
    return sent


def _load_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _save_state(path: Path, state: dict[str, Any]) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(state, indent=2, sort_keys=True))
    os.replace(part, path)


def run_alert(
    state_path: Path,
    *,
    cause: str,
    topic: str,
    message: str,
    now: datetime,
    http: httpx.Client,
) -> bool:
    """Alert once a day for a run-level failure keyed by cause."""
    state = _load_state(state_path)
    last = state.get(cause)
    if isinstance(last, str):
        try:
            if (now - datetime.fromisoformat(last)).total_seconds() < ALERT_INTERVAL_SECONDS:
                return False
        except (ValueError, TypeError):
            pass
    sent = send(topic, "Archive: failing", message, http=http)
    state[cause] = now.isoformat(timespec="seconds")
    try:
        _save_state(state_path, state)
    except OSError as exc:
        logger.warning("Could not record alert state at %s: %s", state_path, exc)
    return sent
