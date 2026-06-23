from __future__ import annotations

import logging
import urllib.request

logger = logging.getLogger(__name__)


def send_ntfy_message(topic: str, title: str, message: str, tags: str | None = None) -> None:
    request = urllib.request.Request(
        f"https://ntfy.sh/{topic}",
        data=message.encode("utf-8"),
        method="POST",
        headers={"Title": title},
    )
    if tags:
        request.add_header("Tags", tags)
    try:
        urllib.request.urlopen(request, timeout=10)
    except Exception as exc:
        logger.warning("Failed to send ntfy notification: %s", exc)
