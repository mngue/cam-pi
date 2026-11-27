"""The Pi's upload worker against jupiter's real ingest routes."""

from datetime import datetime, timedelta

import httpx
import pytest

from catcam.archive.index import ArchiveIndex
from catcam.recordings import repository as db
from catcam.upload import client as upload_client
from catcam.upload.client import Forbidden, IngestClient, Retryable, make_http_client
from catcam.upload.config import UploadConfig
from catcam.upload.worker import UploadWorker
from tests.archive_fakes import fake_bytes
from tests.upload_rig import Jupiter

# jupiter's ingest judges the window with its real clock, so the clips must
# be recent for real.
NOW = datetime.now().replace(second=0, microsecond=0)
CONFIG = UploadConfig(url="unused", camera_id="venus")


@pytest.fixture(autouse=True)
def pi_db(tmp_path):
    db.close_db()
    db.init_db(tmp_path / "pi" / "recordings.db")
    yield
    db.close_db()


@pytest.fixture
def jupiter(tmp_path):
    with Jupiter(tmp_path) as j:
        yield j


def clip(tmp_path, when: datetime, *, size=20_000, thumbnail=True, saved=False) -> str:
    rid = when.strftime("%Y-%m-%d_%H-%M-%S")
    d = tmp_path / "pi" / "recordings" / rid
    d.mkdir(parents=True)
    (d / "video.mp4").write_bytes(fake_bytes(f"{rid}:v", size))
    if thumbnail:
        (d / "thumbnail_sm.jpg").write_bytes(fake_bytes(f"{rid}:t", 500))
    db.insert_recording(rid, when.strftime("%Y-%m-%d %H:%M:%S"), size, thumbnail)
    if saved:
        db.set_saved(rid, True)
    return rid


def worker(tmp_path, url, *, viewers=lambda: 0, http=None):
    return UploadWorker(
        CONFIG,
        IngestClient(url, "venus", http or make_http_client()),
        recordings_dir=tmp_path / "pi" / "recordings",
        viewer_count=viewers,
        now=lambda: NOW,
    )


def results():
    rows = db._require_conn().execute("SELECT id, upload_result FROM recordings ORDER BY id").fetchall()
    return {r["id"]: r["upload_result"] for r in rows}


def test_new_clips_are_checked_then_uploaded_newest_first(tmp_path, jupiter):
    older = clip(tmp_path, NOW - timedelta(minutes=5))
    newer = clip(tmp_path, NOW - timedelta(minutes=1), thumbnail=False)
    w = worker(tmp_path, jupiter.url)

    assert w.run_once() is True
    assert w.run_once() is False  # queue drained

    assert results() == {older: "stored", newer: "stored"}
    with ArchiveIndex(jupiter.config.db_path) as index:
        rows, _ = index.page(camera_id="venus")
    assert [r["id"] for r in rows] == [newer, older]
    assert (jupiter.config.clips_dir / "venus" / older / "thumbnail_sm.jpg").read_bytes() == fake_bytes(f"{older}:t", 500)
    assert not (jupiter.config.clips_dir / "venus" / newer / "thumbnail_sm.jpg").exists()
    assert w.status()["pending"] == 0 and w.status()["last_success_at"] == NOW.isoformat(timespec="seconds")


def test_a_backlog_jupiter_already_holds_drains_without_uploads(tmp_path, jupiter):
    rid = clip(tmp_path, NOW - timedelta(minutes=5))
    worker(tmp_path, jupiter.url).run_once()
    db.close_db()
    db.init_db(tmp_path / "pi" / "recordings.db")
    db._require_conn().execute("UPDATE recordings SET uploaded_at = NULL, upload_result = NULL")
    requests = []

    class Spy(httpx.BaseTransport):
        inner = httpx.HTTPTransport()

        def handle_request(self, request):
            requests.append((request.method, request.url.path))
            return self.inner.handle_request(request)

    worker(tmp_path, jupiter.url, http=httpx.Client(transport=Spy())).run_once()

    assert results() == {rid: "have"}
    assert requests == [("POST", "/ingest/venus/check")]


def test_an_old_unsaved_clip_is_declined_and_a_saved_one_uploaded(tmp_path, jupiter):
    old = clip(tmp_path, NOW - timedelta(days=30))
    kept = clip(tmp_path, NOW - timedelta(days=31), saved=True)

    worker(tmp_path, jupiter.url).run_once()

    assert results() == {old: "declined", kept: "stored"}
    with ArchiveIndex(jupiter.config.db_path) as index:
        assert index.get("venus", kept)["saved"] is True


def test_a_clip_deleted_on_jupiter_is_declined_when_pushed_again(tmp_path, jupiter):
    rid = clip(tmp_path, NOW - timedelta(minutes=5))
    worker(tmp_path, jupiter.url).run_once()
    # Deleted in jupiter's UI (the forward to the Pi fails: no Pi here).
    assert httpx.request("DELETE", f"{jupiter.url}/cameras/venus/recordings", json=[rid]).json()["deleted"] == [rid]
    db._require_conn().execute("UPDATE recordings SET uploaded_at = NULL, upload_result = NULL")

    worker(tmp_path, jupiter.url).run_once()

    assert results() == {rid: "declined"}
    assert not (jupiter.config.clips_dir / "venus" / rid).exists()


def test_a_viewer_pauses_the_upload_and_it_resumes_after(tmp_path, jupiter, monkeypatch):
    from catcam.upload import worker as worker_module

    monkeypatch.setattr(worker_module, "VIEWER_POLL_SECONDS", 0.01)
    rid = clip(tmp_path, NOW - timedelta(minutes=1), size=2_000_000)
    calls = {"n": 0}

    def viewers():
        # A viewer shows up during the first transfer, then leaves.
        calls["n"] += 1
        return 1 if 3 <= calls["n"] <= 6 else 0

    w = worker(tmp_path, jupiter.url, viewers=viewers)
    w.run_once()

    assert results() == {rid: "stored"}
    assert calls["n"] > 6
    assert w.status()["paused"] is False


def test_forbidden_stops_the_worker_and_shows_in_status(tmp_path):
    with Jupiter(tmp_path) as j:
        j.cameras[0]["upload_from"] = "100.64.0.9"  # not loopback
        clip(tmp_path, NOW - timedelta(minutes=1))
        w = worker(tmp_path, j.url)
        with pytest.raises(Forbidden):
            w.run_once()
        w.start()
        w._thread.join(timeout=5)
        assert w.stopped_for_good is True
        assert w.status()["last_error"] == "forbidden"
        assert w.status()["pending"] == 1


def test_jupiter_down_is_retryable_and_the_clip_stays_pending(tmp_path):
    rid = clip(tmp_path, NOW - timedelta(minutes=1))
    w = worker(tmp_path, "http://127.0.0.1:9")
    with pytest.raises(Retryable):
        w.run_once()
    assert results() == {rid: None}


def test_a_missing_video_is_rejected_and_does_not_block_the_next(tmp_path, jupiter):
    gone = clip(tmp_path, NOW - timedelta(minutes=2))
    (tmp_path / "pi" / "recordings" / gone / "video.mp4").unlink()
    ok = clip(tmp_path, NOW - timedelta(minutes=1))

    worker(tmp_path, jupiter.url).run_once()

    assert results() == {gone: "rejected", ok: "stored"}


def test_a_restart_mid_upload_resends_the_clip(tmp_path, jupiter):
    rid = clip(tmp_path, NOW - timedelta(minutes=1))
    # First attempt: the PUTs land, the commit never happens.
    w = worker(tmp_path, jupiter.url)
    files = {"video.mp4": tmp_path / "pi" / "recordings" / rid / "video.mp4"}
    w._send(rid, files, False)
    assert (jupiter.config.clips_dir / "venus" / f"{rid}.incoming" / "video.mp4").exists()
    assert results() == {rid: None}

    worker(tmp_path, jupiter.url).run_once()

    assert results() == {rid: "stored"}
    assert not (jupiter.config.clips_dir / "venus" / f"{rid}.incoming").exists()


def test_a_corrupted_transfer_is_retried_once(tmp_path, jupiter, monkeypatch):
    rid = clip(tmp_path, NOW - timedelta(minutes=1))
    real = upload_client.sha256_file
    flips = {"n": 0}

    def wrong_once(path):
        flips["n"] += 1
        return "0" * 64 if flips["n"] == 1 else real(path)

    monkeypatch.setattr("catcam.upload.worker.sha256_file", wrong_once)
    worker(tmp_path, jupiter.url).run_once()
    assert results() == {rid: "stored"}


def test_the_upload_package_does_not_import_the_camera_stack():
    import subprocess
    import sys
    from pathlib import Path

    code = (
        "import sys, catcam.upload, catcam.upload.worker, catcam.upload.client, catcam.upload.config; "
        "print(sorted(m for m in sys.modules if m.startswith(('catcam.camera', 'catcam.state'))))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         cwd=Path(__file__).parent.parent)
    assert out.stdout.strip() == "[]"


def test_an_id_jupiter_would_refuse_is_rejected_locally_and_does_not_block_the_batch(tmp_path, jupiter):
    good = clip(tmp_path, NOW - timedelta(minutes=1))
    d = tmp_path / "pi" / "recordings" / "backup"
    d.mkdir()
    (d / "video.mp4").write_bytes(b"x")
    db.insert_recording("backup", "2026-10-29 12:30:00", 1, False)

    worker(tmp_path, jupiter.url).run_once()

    assert results() == {"backup": "rejected", good: "stored"}


def test_a_thumbnail_replaced_mid_upload_still_commits(tmp_path, jupiter, monkeypatch):
    """The analyzer can os.replace() thumbnail_sm.jpg while the worker sends
    it; the hash, size and bytes must all describe one version."""
    rid = clip(tmp_path, NOW - timedelta(minutes=1))
    thumb = tmp_path / "pi" / "recordings" / rid / "thumbnail_sm.jpg"
    real_put = IngestClient.put_file

    def put_then_promote(self, rid_, name, source, sha256, size, **kw):
        real_put(self, rid_, name, source, sha256, size, **kw)
        if name == "thumbnail_sm.jpg":
            thumb.write_bytes(fake_bytes("promoted", 1234))  # a different size

    monkeypatch.setattr(IngestClient, "put_file", put_then_promote)
    worker(tmp_path, jupiter.url).run_once()

    assert results() == {rid: "stored"}


def test_have_and_declined_answers_count_as_progress(tmp_path, jupiter):
    rid = clip(tmp_path, NOW - timedelta(days=30))  # outside the window: declined
    w = worker(tmp_path, jupiter.url)
    w.run_once()
    assert results() == {rid: "declined"}
    assert w.status()["last_success_at"] == NOW.isoformat(timespec="seconds")


def test_the_worker_reports_an_aware_time_by_default(tmp_path):
    from catcam.upload.worker import _aware_now

    assert _aware_now().tzinfo is not None
