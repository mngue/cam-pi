from datetime import datetime, timedelta, timezone

import httpx

from catcam.archive import notify
from catcam.archive.config import ArchiveConfig, GIB
from catcam.archive.index import ArchiveIndex, epoch

TZ = timezone(timedelta(hours=-4))
NOW = datetime(2026, 10, 29, 12, 0, 0, tzinfo=TZ)
CAMERA = {"id": "venus", "name": "Venus"}


class Posts:
    def __init__(self):
        self.sent = []

    def client(self):
        def handle(request):
            self.sent.append((request.headers.get("Title"), request.content.decode()))
            return httpx.Response(200)

        return httpx.Client(transport=httpx.MockTransport(handle))


def make(tmp_path, cooldown=300):
    config = ArchiveConfig(data_dir=tmp_path, clips_dir=tmp_path / "c", max_age_days=14, max_bytes=GIB,
                           min_free_bytes=0, analysis_grace_seconds=0, page_size=10, alert_after_hours=6,
                           ntfy_topic="topic", notification_cooldown=cooldown)
    return config, ArchiveIndex(config.db_path)


def cat_clip(index, when, cat=True):
    ts = when.isoformat(timespec="seconds")
    rid = when.strftime("%Y-%m-%d_%H-%M-%S")
    index.upsert({"camera_id": "venus", "id": rid, "ts": epoch(ts), "timestamp": ts, "size": 1, "analyzed": True,
                  "has_cat": cat, "has_human": False, "saved": False, "archived_at": ts, "last_seen_at": ts})
    return rid


def test_notifies_for_a_new_cat_and_counts_the_batch(tmp_path):
    config, index = make(tmp_path)
    a = cat_clip(index, NOW - timedelta(minutes=2))
    b = cat_clip(index, NOW - timedelta(minutes=1))
    posts = Posts()

    assert notify.cat_detected(config, index, CAMERA, [a, b], now=NOW, http=posts.client())

    assert posts.sent == [("Cat on Venus", "Cat on Venus at 11:59 (2 clips)")]


def test_within_the_cooldown_of_the_previous_cat_clip_is_silent(tmp_path):
    config, index = make(tmp_path, cooldown=300)
    cat_clip(index, NOW - timedelta(minutes=10))  # the previous run's cat
    new = cat_clip(index, NOW - timedelta(minutes=7))  # 180 s later: lingering cat

    assert not notify.cat_detected(config, index, CAMERA, [new], now=NOW, http=Posts().client())


def test_past_the_cooldown_notifies_again(tmp_path):
    config, index = make(tmp_path, cooldown=300)
    cat_clip(index, NOW - timedelta(minutes=20))
    new = cat_clip(index, NOW - timedelta(minutes=1))  # 19 min later
    posts = Posts()

    assert notify.cat_detected(config, index, CAMERA, [new], now=NOW, http=posts.client())
    assert len(posts.sent) == 1


def test_no_topic_or_no_cats_is_silent(tmp_path):
    config, index = make(tmp_path)
    rid = cat_clip(index, NOW)
    silent = ArchiveConfig(**{**config.__dict__, "ntfy_topic": ""})
    assert not notify.cat_detected(silent, index, CAMERA, [rid], now=NOW, http=Posts().client())
    assert not notify.cat_detected(config, index, CAMERA, [], now=NOW, http=Posts().client())
