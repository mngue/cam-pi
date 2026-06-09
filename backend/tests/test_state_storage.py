import json
import pytest


@pytest.fixture(autouse=True)
def isolated_db():
    import db
    db.close_db()
    yield
    db.close_db()


def test_migrate_flat_recordings(tmp_path):
    """Flat .mp4 + .jpg pairs are moved into timestamp subdirectories."""
    (tmp_path / "2026-05-25_10-30-00.mp4").write_bytes(b"fake video")
    (tmp_path / "2026-05-25_10-30-00.jpg").write_bytes(b"fake thumb")
    (tmp_path / "2026-05-25_11-00-00.mp4").write_bytes(b"fake video 2")

    from state import CameraStateMachine
    CameraStateMachine(recordings_dir=str(tmp_path), db_path=tmp_path / "recordings.db")

    assert (tmp_path / "2026-05-25_10-30-00" / "video.mp4").exists()
    assert (tmp_path / "2026-05-25_10-30-00" / "thumbnail.jpg").exists()
    assert (tmp_path / "2026-05-25_11-00-00" / "video.mp4").exists()
    assert not (tmp_path / "2026-05-25_11-00-00" / "thumbnail.jpg").exists()
    assert not (tmp_path / "2026-05-25_10-30-00.mp4").exists()
    assert not (tmp_path / "2026-05-25_10-30-00.jpg").exists()


def test_migrate_idempotent(tmp_path):
    """Migration skips recordings already in subdirectory layout."""
    rec_dir = tmp_path / "2026-05-25_10-30-00"
    rec_dir.mkdir()
    (rec_dir / "video.mp4").write_bytes(b"fake video")

    from state import CameraStateMachine
    CameraStateMachine(recordings_dir=str(tmp_path), db_path=tmp_path / "recordings.db")

    assert (rec_dir / "video.mp4").exists()


def test_get_recordings_lists_subdirectory_items(tmp_path):
    """get_recordings returns entries from subdirectory layout."""
    rec_dir = tmp_path / "2026-05-25_10-30-00"
    rec_dir.mkdir()
    (rec_dir / "video.mp4").write_bytes(b"x" * 2048)
    (rec_dir / "thumbnail.jpg").write_bytes(b"thumb")

    from state import CameraStateMachine
    sm = CameraStateMachine(recordings_dir=str(tmp_path), db_path=tmp_path / "recordings.db")
    import db
    db.index_recording_dir(rec_dir)
    recs = sm.get_recordings()

    assert len(recs) == 1
    assert recs[0]["id"] == "2026-05-25_10-30-00"
    assert recs[0]["has_thumbnail"] is True
    assert recs[0]["analyzed"] is False
    assert recs[0]["has_human"] is False
    assert recs[0]["has_cat"] is False


def test_get_recordings_reads_detections_json(tmp_path):
    """get_recordings populates has_human/has_cat from detections.json when present."""
    rec_dir = tmp_path / "2026-05-25_10-30-00"
    rec_dir.mkdir()
    (rec_dir / "video.mp4").write_bytes(b"x")
    (rec_dir / "detections.json").write_text(json.dumps({
        "has_human": True,
        "has_cat": False,
        "analyzed_at": "2026-05-25T10:31:00",
        "frames": [],
    }))

    from state import CameraStateMachine
    sm = CameraStateMachine(recordings_dir=str(tmp_path), db_path=tmp_path / "recordings.db")
    import db
    db.index_recording_dir(rec_dir)
    recs = sm.get_recordings()

    assert recs[0]["has_human"] is True
    assert recs[0]["has_cat"] is False
    assert recs[0]["analyzed"] is True
