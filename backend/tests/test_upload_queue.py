"""The Pi's upload queue in recordings.db."""

import sqlite3

import pytest

from catcam.recordings import repository as db


@pytest.fixture(autouse=True)
def fresh(tmp_path):
    db.close_db()
    db.init_db(tmp_path / "r.db")
    yield
    db.close_db()


def add(rid, stamp):
    db.insert_recording(rid, stamp, 1, False)


def test_new_recordings_are_pending_newest_first():
    add("2026-10-29_10-00-00", "2026-10-29 10:00:00")
    add("2026-10-29_11-00-00", "2026-10-29 11:00:00")
    add("2026-10-29_09-00-00", "2026-10-29 09:00:00")

    assert [r["id"] for r in db.pending_uploads(2)] == ["2026-10-29_11-00-00", "2026-10-29_10-00-00"]
    assert db.pending_upload_count() == 3


def test_marking_takes_a_clip_off_the_queue_and_only_done_ones_are_deletable():
    for i, result in enumerate(("stored", "have", "declined", "rejected")):
        add(f"2026-10-29_1{i}-00-00", f"2026-10-29 1{i}:00:00")
        db.mark_uploaded(f"2026-10-29_1{i}-00-00", result, "2026-10-29T12:00:00")
    add("2026-10-29_15-00-00", "2026-10-29 15:00:00")

    assert db.pending_upload_count() == 1
    assert db.uploaded_ids() == {"2026-10-29_10-00-00", "2026-10-29_11-00-00", "2026-10-29_12-00-00"}


def test_an_older_database_gains_the_queue_with_every_clip_pending(tmp_path):
    db.close_db()
    path = tmp_path / "old.db"
    legacy = sqlite3.connect(path)
    legacy.executescript(
        """
        CREATE TABLE recordings (
          id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, size INTEGER NOT NULL,
          has_thumbnail INTEGER NOT NULL DEFAULT 0, analyzed INTEGER NOT NULL DEFAULT 0,
          has_human INTEGER NOT NULL DEFAULT 0, has_cat INTEGER NOT NULL DEFAULT 0,
          analyzed_at TEXT, saved INTEGER NOT NULL DEFAULT 0
        );
        INSERT INTO recordings (id, timestamp, size) VALUES ('a', '2026-10-29 10:00:00', 5);
        """
    )
    legacy.commit()
    legacy.close()

    db.init_db(path)
    assert db.pending_upload_count() == 1
    db.close_db()
    db.init_db(path)  # idempotent
    assert db.pending_upload_count() == 1


def test_finished_ids_include_rejected_but_uploaded_ids_do_not():
    add("2026-10-29_10-00-00", "2026-10-29 10:00:00")
    db.mark_uploaded("2026-10-29_10-00-00", "rejected", "x")
    assert db.finished_upload_ids() == {"2026-10-29_10-00-00"}
    assert db.uploaded_ids() == set()
    assert db.rejected_upload_count() == 1
    assert db.upload_marks() == {"2026-10-29_10-00-00": ("x", "rejected")}
