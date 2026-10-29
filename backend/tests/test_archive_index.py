from datetime import datetime, timedelta, timezone

import pytest

from catcam.archive.index import SCHEMA_VERSION, ArchiveIndex, decode_cursor, encode_cursor, epoch

EST = timezone(timedelta(hours=-5))
EDT = timezone(timedelta(hours=-4))


@pytest.fixture
def index(tmp_path):
    with ArchiveIndex(tmp_path / "archive.db") as idx:
        yield idx


def row(camera_id: str, when: datetime, **overrides):
    timestamp = when.isoformat(timespec="seconds")
    base = {
        "camera_id": camera_id,
        "id": when.strftime("%Y-%m-%d_%H-%M-%S"),
        "ts": epoch(timestamp),
        "timestamp": timestamp,
        "size": 1000,
        "analyzed": True,
        "has_cat": False,
        "has_human": False,
        "saved": False,
        "archived_at": "2026-10-27T12:00:00-04:00",
        "last_seen_at": "2026-10-27T12:00:00-04:00",
    }
    base.update(overrides)
    return base


def test_schema_version_is_recorded_and_reopen_is_idempotent(tmp_path):
    path = tmp_path / "archive.db"
    with ArchiveIndex(path) as idx:
        assert idx.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert idx.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    with ArchiveIndex(path) as idx:
        assert idx.total_bytes() == 0


def test_upsert_is_idempotent_and_clears_a_tombstone(index):
    r = row("venus", datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT))
    index.upsert(r)
    index.upsert(dict(r, size=2000))

    assert index.get("venus", r["id"])["size"] == 2000
    assert index.total_bytes() == 2000

    assert index.prune("venus", r["id"], reason="age", at="2026-10-28T00:00:00-04:00")
    assert index.is_pruned("venus", r["id"])
    assert index.get("venus", r["id"]) is None
    assert index.total_bytes() == 0

    index.upsert(r)
    assert not index.is_pruned("venus", r["id"])
    assert index.get("venus", r["id"]) is not None


def test_prune_of_a_missing_row_is_a_no_op(index):
    assert index.prune("venus", "2026-01-01_00-00-00", reason="size", at="x") is False
    assert not index.is_pruned("venus", "2026-01-01_00-00-00")


def test_oldest_unsaved_orders_by_ts_across_cameras_and_dst(index):
    # Fall-back: 01:30 EDT (05:30 UTC) happens before 01:15 EST (06:15 UTC),
    # though "01:30-04:00" sorts after "01:15-05:00" as text.
    before_fallback = datetime(2026, 11, 1, 1, 30, 0, tzinfo=EDT)
    after_fallback = datetime(2026, 11, 1, 1, 15, 0, tzinfo=EST)
    assert before_fallback.isoformat() > after_fallback.isoformat()  # text order is wrong
    index.upsert(row("venus", after_fallback))
    index.upsert(row("pi4cam", before_fallback))
    index.upsert(row("venus", datetime(2026, 11, 2, 9, 0, 0, tzinfo=EST), saved=True))
    index.upsert(row("pi4cam", datetime(2026, 11, 3, 9, 0, 0, tzinfo=EST)))

    oldest = index.oldest_unsaved(limit=10)

    assert [(r["camera_id"], r["timestamp"]) for r in oldest] == [
        ("pi4cam", before_fallback.isoformat()),
        ("venus", after_fallback.isoformat()),
        ("pi4cam", "2026-11-03T09:00:00-05:00"),
    ]
    cutoff = epoch("2026-11-02T00:00:00-05:00")
    assert len(index.unsaved_older_than(cutoff)) == 2


def test_page_visits_every_row_once_when_cameras_share_a_second(index):
    when = datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT)
    expected = []
    for minute in range(5):
        at = when - timedelta(minutes=minute)
        for cam in ("venus", "pi4cam", "officepi"):
            index.upsert(row(cam, at))
            expected.append((cam, at.strftime("%Y-%m-%d_%H-%M-%S")))

    seen = []
    cursor = None
    pages = 0
    while True:
        rows, cursor = index.page(limit=4, cursor=cursor)
        pages += 1
        seen.extend((r["camera_id"], r["id"]) for r in rows)
        if cursor is None:
            break

    assert pages == 4
    assert sorted(seen) == sorted(expected)
    assert len(seen) == len(set(seen))
    # Newest first, and within a second the cameras in a stable order.
    assert seen[0][1] == when.strftime("%Y-%m-%d_%H-%M-%S")
    assert [c for c, _ in seen[:3]] == ["venus", "pi4cam", "officepi"]


def test_page_filters(index):
    when = datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT)
    index.upsert(row("venus", when, has_cat=True))
    index.upsert(row("venus", when - timedelta(minutes=1), has_human=True, saved=True))
    index.upsert(row("pi4cam", when - timedelta(minutes=2), has_cat=True, saved=True))

    assert len(index.page(subject="cat")[0]) == 2
    assert len(index.page(subject="human")[0]) == 1
    assert len(index.page(saved=True)[0]) == 2
    assert len(index.page(camera_id="pi4cam")[0]) == 1
    assert len(index.page(camera_id="venus", subject="cat")[0]) == 1
    assert index.page(camera_id="nope")[0] == []


@pytest.mark.parametrize(
    "shape",
    [
        {},
        {"cursor": True},
        {"camera_id": "venus"},
        {"camera_id": "venus", "cursor": True},
        {"subject": "cat"},
        {"subject": "cat", "cursor": True},
        {"saved": True},
        {"saved": True, "cursor": True},
    ],
)
def test_page_shapes_use_an_index_without_a_temp_sort(index, shape):
    when = datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT)
    for minute in range(50):
        index.upsert(row("venus", when - timedelta(minutes=minute), has_cat=minute % 2 == 0))
        index.upsert(row("pi4cam", when - timedelta(minutes=minute), saved=minute % 5 == 0))
    index.conn.execute("ANALYZE")

    plan = index.page_plan(**shape)

    assert any("USING" in step and "INDEX" in step for step in plan), plan
    assert not any("TEMP B-TREE" in step for step in plan), plan


def test_cursor_round_trips_and_rejects_junk():
    cursor = encode_cursor(1761580800, "venus", "2026-10-27_12-00-00")
    assert decode_cursor(cursor) == (1761580800, "venus", "2026-10-27_12-00-00")
    with pytest.raises(ValueError):
        decode_cursor("not-base64!!")
    with pytest.raises(ValueError):
        decode_cursor(encode_cursor(1, "a", "b")[:-3] + "zzz")


def test_sync_state_and_alerts(index):
    now = datetime(2026, 10, 27, 18, 0, 0, tzinfo=EDT)
    index.record_failure("venus", "connect error", (now - timedelta(hours=7)).isoformat())
    index.record_failure("venus", "connect error", (now - timedelta(hours=1)).isoformat())
    index.record_success("pi4cam", (now - timedelta(minutes=5)).isoformat())
    index.record_failure("officepi", "off", (now - timedelta(hours=1)).isoformat())

    assert index.sync_state("venus")["consecutive_failures"] == 2
    assert index.sync_state("pi4cam")["consecutive_failures"] == 0

    due = index.due_alerts(now, after_hours=6)
    assert [d["camera_id"] for d in due] == ["venus"]

    index.mark_alerted("venus", now.isoformat())
    assert index.due_alerts(now + timedelta(hours=1), after_hours=6) == []
    # A day later venus is due again, and officepi (down for 26 h) for the first time.
    later = now + timedelta(hours=25)
    assert sorted(d["camera_id"] for d in index.due_alerts(later, after_hours=6)) == ["officepi", "venus"]
    index.mark_alerted("officepi", later.isoformat())

    index.record_success("venus", later.isoformat())
    assert index.sync_state("venus")["last_error"] is None
    assert index.sync_state("venus")["failing_since"] is None
    assert index.due_alerts(later + timedelta(hours=1), after_hours=6) == []


def test_alert_after_a_success_counts_from_that_success(index):
    now = datetime(2026, 10, 27, 18, 0, 0, tzinfo=EDT)
    index.record_success("venus", (now - timedelta(hours=3)).isoformat())
    index.record_failure("venus", "timeout", (now - timedelta(hours=2)).isoformat())

    assert index.due_alerts(now, after_hours=6) == []
    assert [d["camera_id"] for d in index.due_alerts(now + timedelta(hours=4), after_hours=6)] == ["venus"]


def test_stats_covers_cameras_with_and_without_rows(index):
    when = datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT)
    index.upsert(row("venus", when, size=10))
    index.upsert(row("venus", when - timedelta(hours=1), size=20, saved=True))
    index.record_success("venus", when.isoformat())
    index.record_failure("officepi", "off", when.isoformat())

    stats = {s["camera_id"]: s for s in index.stats()}

    assert stats["venus"]["count"] == 2
    assert stats["venus"]["bytes"] == 30
    assert stats["venus"]["saved"] == 1
    assert stats["venus"]["oldest"] == "2026-10-27T11:00:00-04:00"
    assert stats["officepi"]["count"] == 0
    assert stats["officepi"]["last_error"] == "off"


# -- phase 2: serving ------------------------------------------------------


def test_v1_database_migrates_to_v2_keeping_rows(tmp_path):
    import sqlite3

    from catcam.archive import index as index_module

    path = tmp_path / "archive.db"
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.executescript(f"BEGIN;{index_module._SCHEMA_V1}PRAGMA user_version = 1;COMMIT;")
    conn.execute(
        "INSERT INTO recordings (camera_id, id, ts, timestamp, size, analyzed, has_cat, has_human, saved, "
        "archived_at, last_seen_at) VALUES ('venus', '2026-10-27_12-00-00', 1, 't', 5, 1, 0, 0, 1, 'a', 'l')"
    )
    conn.close()

    with ArchiveIndex(path) as idx:
        assert idx.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        got = idx.get("venus", "2026-10-27_12-00-00")
        assert got["saved"] is True and got["saved_by_server"] is False


def test_set_saved_wins_over_the_mirror_and_survives_upsert(index):
    r = row("venus", datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT))
    index.upsert(r)
    assert index.set_saved("venus", r["id"], True)["saved"] is True
    assert index.set_saved("venus", "nope", True) is None

    # The Pi's listing says unsaved; jupiter's decision stands.
    index.update_flags("venus", r["id"], saved=False, last_seen_at="x")
    assert index.get("venus", r["id"])["saved"] is True

    # An analysis-refresh upsert carries the server's flag over.
    index.upsert(dict(r, analyzed=True, saved=False))
    got = index.get("venus", r["id"])
    assert got["saved"] is True and got["saved_by_server"] is True

    # Unsaving through the server sticks the same way.
    index.set_saved("venus", r["id"], False)
    index.update_flags("venus", r["id"], saved=True, last_seen_at="x")
    assert index.get("venus", r["id"])["saved"] is False


def test_before_ts_is_strict(index):
    when = datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT)
    rows = [row("venus", when - timedelta(minutes=m)) for m in range(3)]
    for r in rows:
        index.upsert(r)

    page, _ = index.page(before_ts=rows[1]["ts"])

    assert [r["id"] for r in page] == [rows[2]["id"]]


@pytest.mark.parametrize(
    "shape",
    [{"before_ts": 1}, {"before_ts": 1, "camera_id": "venus"}, {"before_ts": 1, "subject": "cat"}],
)
def test_before_ts_shapes_use_an_index(index, shape):
    when = datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT)
    for minute in range(50):
        index.upsert(row("venus", when - timedelta(minutes=minute), has_cat=minute % 2 == 0))
    index.conn.execute("ANALYZE")
    plan = index.page_plan(**shape)
    assert not any("TEMP B-TREE" in step for step in plan), plan


# -- phase 3: detections ---------------------------------------------------


def _frames(cat=True):
    return [
        {"frame_index": 7, "timestamp_sec": 0.7, "thumbnail": "00007.jpg",
         "detections": [{"class": "cat" if cat else "person", "confidence": 0.9, "box": {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}}]},
        {"frame_index": 21, "timestamp_sec": 2.1, "thumbnail": "00021.jpg", "detections": []},
    ]


def test_v2_database_migrates_to_v3_keeping_rows(tmp_path):
    import sqlite3

    from catcam.archive import index as index_module

    path = tmp_path / "archive.db"
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.executescript(f"BEGIN;{index_module._SCHEMA_V1}{index_module._SCHEMA_V2}PRAGMA user_version = 2;COMMIT;")
    conn.execute(
        "INSERT INTO recordings (camera_id, id, ts, timestamp, size, analyzed, has_cat, has_human, saved, "
        "archived_at, last_seen_at, saved_by_server) VALUES ('venus', '2026-10-27_12-00-00', 1, 't', 5, 1, 1, 0, 0, 'a', 'l', 0)"
    )
    conn.close()

    with ArchiveIndex(path) as idx:
        assert idx.conn.execute("PRAGMA user_version").fetchone()[0] == 3
        got = idx.get("venus", "2026-10-27_12-00-00")
        assert got["has_cat"] is True and got["analyzed_by"] is None
        assert idx.get_detections("venus", "2026-10-27_12-00-00")["frames"] == []
        assert not idx.has_detection_rows("venus", "2026-10-27_12-00-00")


def test_record_analysis_round_trips_and_replaces(index):
    r = row("venus", datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT), analyzed=False)
    index.upsert(r)
    assert index.get_detections("venus", r["id"]) is None
    assert index.unanalyzed() == [index.get("venus", r["id"])]

    assert index.record_analysis("venus", r["id"], has_cat=True, has_human=False,
                                 analyzed_at="2026-10-29T12:00:00-04:00", analyzed_by="jupiter", frames=_frames())
    got = index.get("venus", r["id"])
    assert got["analyzed"] is True and got["has_cat"] is True and got["analyzed_by"] == "jupiter"
    payload = index.get_detections("venus", r["id"])
    assert payload["has_cat"] is True
    assert [f["frame_index"] for f in payload["frames"]] == [7, 21]
    assert payload["frames"][0]["detections"][0]["box"] == {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}
    assert payload["frames"][1]["detections"] == []
    assert index.unanalyzed() == []
    assert index.last_cat_at("venus") == r["ts"]

    # Re-analysis replaces, never duplicates.
    index.record_analysis("venus", r["id"], has_cat=False, has_human=True,
                          analyzed_at="x", analyzed_by="jupiter", frames=_frames(cat=False))
    payload = index.get_detections("venus", r["id"])
    assert payload["has_human"] is True and payload["has_cat"] is False
    assert index.conn.execute("SELECT COUNT(*) FROM detections").fetchone()[0] == 1
    assert index.last_cat_at("venus") is None

    assert index.record_analysis("venus", "nope", has_cat=False, has_human=False,
                                 analyzed_at="x", analyzed_by="jupiter", frames=[]) is False


def test_prune_cascades_detections(index):
    r = row("venus", datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT))
    index.upsert(r)
    index.record_analysis("venus", r["id"], has_cat=True, has_human=False, analyzed_at="x", analyzed_by="jupiter", frames=_frames())

    index.prune("venus", r["id"], reason="age", at="y")

    assert index.conn.execute("SELECT COUNT(*) FROM detection_frames").fetchone()[0] == 0
    assert index.conn.execute("SELECT COUNT(*) FROM detections").fetchone()[0] == 0


def test_jupiter_analysis_survives_a_node_refresh_upsert(index):
    r = row("venus", datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT), analyzed=False)
    index.upsert(r)
    index.record_analysis("venus", r["id"], has_cat=True, has_human=False, analyzed_at="j", analyzed_by="jupiter", frames=_frames())

    # The node later analyzes the same clip and the sync re-upserts its row.
    index.upsert(dict(r, analyzed=True, has_cat=False, has_human=True))

    got = index.get("venus", r["id"])
    assert got["analyzed_by"] == "jupiter" and got["has_cat"] is True and got["has_human"] is False
    assert got["analyzed_at"] == "j"


def test_unanalyzed_is_oldest_first_bounded_and_per_camera(index):
    when = datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT)
    for m in range(5):
        index.upsert(row("venus" if m % 2 else "pi4cam", when - timedelta(minutes=m), analyzed=False))
    index.upsert(row("venus", when + timedelta(minutes=1), analyzed=True))

    everything = index.unanalyzed()
    assert [r["ts"] for r in everything] == sorted(r["ts"] for r in everything)
    assert len(everything) == 5 and index.pending_count() == 5
    assert len(index.unanalyzed(limit=2)) == 2
    assert {r["camera_id"] for r in index.unanalyzed(camera_id="venus")} == {"venus"}
    index.record_analysis("venus", everything[1]["id"], has_cat=False, has_human=False,
                          analyzed_at="2026-10-29T12:00:00-04:00", analyzed_by="jupiter", frames=[])
    assert index.analyzed_since("2026-10-29T00:00:00-04:00") == 1


# -- regressions from the phase 3 review --------------------------------------


def test_reopened_file_database_still_cascades_and_replaces(tmp_path):
    """The first open migrates; every later open must still enforce foreign
    keys and never double a clip's detections or leave them after a prune."""
    path = tmp_path / "archive.db"
    r = row("venus", datetime(2026, 10, 27, 12, 0, 0, tzinfo=EDT))
    frames = [{"frame_index": 7, "timestamp_sec": 0.7, "thumbnail": "00007.jpg",
               "detections": [{"class": "cat", "confidence": 0.9, "box": {"x": 0, "y": 0, "w": 0.5, "h": 0.5}}]}]
    with ArchiveIndex(path) as idx:
        idx.upsert(r)
        idx.record_analysis("venus", r["id"], has_cat=True, has_human=False, analyzed_at="x", analyzed_by="jupiter", frames=frames)

    with ArchiveIndex(path) as idx:
        assert idx.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        idx.record_analysis("venus", r["id"], has_cat=True, has_human=False, analyzed_at="y", analyzed_by="jupiter", frames=frames)
        assert idx.conn.execute("SELECT COUNT(*) FROM detections").fetchone()[0] == 1
        assert len(idx.get_detections("venus", r["id"])["frames"][0]["detections"]) == 1
        idx.prune("venus", r["id"], reason="age", at="z")
        assert idx.conn.execute("SELECT COUNT(*) FROM detections").fetchone()[0] == 0
        assert idx.conn.execute("SELECT COUNT(*) FROM detection_frames").fetchone()[0] == 0


# -- phase 4: insert_unless_pruned ---------------------------------------------


def test_insert_unless_pruned_inserts_a_new_clip_once(index):
    r = row("venus", datetime(2026, 10, 27, 10, 0, tzinfo=EDT))
    assert index.insert_unless_pruned(r) is True
    assert index.insert_unless_pruned({**r, "size": 999, "saved": True}) is False
    stored = index.get("venus", r["id"])
    assert stored["size"] == 1000 and stored["saved"] is False  # the existing row is untouched


def test_insert_unless_pruned_never_clears_a_tombstone(index):
    r = row("venus", datetime(2026, 10, 27, 10, 0, tzinfo=EDT))
    index.insert_unless_pruned(r)
    index.prune("venus", r["id"], reason="user", at="x")

    assert index.insert_unless_pruned({**r, "saved": True}) is False
    assert index.get("venus", r["id"]) is None
    assert index.is_pruned("venus", r["id"])
