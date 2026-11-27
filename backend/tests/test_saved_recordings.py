"""Saved recordings: flag, filter, and protection from every deletion path."""

import importlib
import logging
import sqlite3
import sys
import types
from collections import namedtuple
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from catcam.recordings import repository as db

OLD = "2020-01-01_00-00-00"
MID = "2020-01-02_00-00-00"
NEW = "2099-01-01_00-00-00"


@pytest.fixture(autouse=True)
def isolated_db():
    db.close_db()
    yield
    db.close_db()


@pytest.fixture(autouse=True)
def fake_camera_module(monkeypatch):
    fake_camera = types.ModuleType("catcam.camera")
    fake_camera.get_camera = lambda: object()
    fake_camera.is_audio_available = lambda: True
    monkeypatch.setitem(sys.modules, "catcam.camera", fake_camera)
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)
    yield
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)


def make_machine(tmp_path, ids=(OLD, MID, NEW)):
    from catcam.state import CameraStateMachine

    sm = CameraStateMachine(recordings_dir=str(tmp_path / "recs"), db_path=tmp_path / "r.db")
    for rec_id in ids:
        rec_dir = sm.recordings_dir / rec_id
        rec_dir.mkdir()
        (rec_dir / "video.mp4").write_bytes(b"x")
        stamp = rec_id.replace("_", " ", 1)
        stamp = stamp[:11] + stamp[11:].replace("-", ":")
        db.insert_recording(rec_id, stamp, 1, False)
    return sm


def on_disk(sm):
    return {d.name for d in sm.recordings_dir.iterdir() if d.is_dir()}


def force_low_disk(monkeypatch):
    from catcam.state import machine

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(machine.shutil, "disk_usage", lambda _p: usage(10, 10, 0))


def set_retention(monkeypatch, days):
    from catcam.state import machine

    monkeypatch.setattr(machine, "get_settings", lambda: SimpleNamespace(retention_days=days))


# --- repository ---------------------------------------------------------


def test_recordings_start_unsaved_and_can_be_toggled(tmp_path):
    db.init_db(tmp_path / "r.db")
    db.insert_recording(OLD, "2020-01-01 00:00:00", 1, False)
    assert db.list_recordings()[0]["saved"] is False

    assert db.set_saved(OLD, True) is True
    assert db.list_recordings()[0]["saved"] is True
    assert db.set_saved(OLD, False) is True
    assert db.list_recordings()[0]["saved"] is False


def test_set_saved_reports_unknown_recording(tmp_path):
    db.init_db(tmp_path / "r.db")
    assert db.set_saved("nope", True) is False


def test_list_filters_by_saved(tmp_path):
    db.init_db(tmp_path / "r.db")
    db.insert_recording(OLD, "2020-01-01 00:00:00", 1, False)
    db.insert_recording(MID, "2020-01-02 00:00:00", 1, False)
    db.set_saved(OLD, True)

    assert [r["id"] for r in db.list_recordings(saved=True)] == [OLD]
    assert [r["id"] for r in db.list_recordings(saved=False)] == [MID]
    assert len(db.list_recordings()) == 2


def test_legacy_database_gains_the_saved_column(tmp_path):
    path = tmp_path / "legacy.db"
    legacy = sqlite3.connect(path)
    legacy.executescript(
        """
        CREATE TABLE recordings (
          id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, size INTEGER NOT NULL,
          has_thumbnail INTEGER NOT NULL DEFAULT 0, analyzed INTEGER NOT NULL DEFAULT 0,
          has_human INTEGER NOT NULL DEFAULT 0, has_cat INTEGER NOT NULL DEFAULT 0,
          analyzed_at TEXT
        );
        INSERT INTO recordings (id, timestamp, size) VALUES ('old', '2020-01-01 00:00:00', 5);
        """
    )
    legacy.commit()
    legacy.close()

    db.init_db(path)
    assert db.list_recordings()[0]["saved"] is False
    assert db.set_saved("old", True) is True

    # Re-opening an already migrated DB must not fail on the duplicate column.
    db.close_db()
    db.init_db(path)
    assert db.saved_ids() == {"old"}


# --- deletion paths -----------------------------------------------------


def test_manual_delete_skips_saved_recordings(tmp_path):
    sm = make_machine(tmp_path)
    db.set_saved(MID, True)

    deleted, skipped = sm.delete_recordings([OLD, MID])

    assert deleted == [OLD]
    assert skipped == [MID]
    assert on_disk(sm) == {MID, NEW}
    assert {r["id"] for r in db.list_recordings()} == {MID, NEW}


def test_low_disk_cleanup_never_deletes_saved(tmp_path, monkeypatch):
    sm = make_machine(tmp_path)
    set_retention(monkeypatch, 0)
    force_low_disk(monkeypatch)
    db.set_saved(OLD, True)

    sm._free_disk_space()

    assert on_disk(sm) == {OLD}


def test_low_disk_cleanup_warns_when_only_saved_remain(tmp_path, monkeypatch, caplog):
    sm = make_machine(tmp_path, ids=(OLD,))
    set_retention(monkeypatch, 0)
    force_low_disk(monkeypatch)
    db.set_saved(OLD, True)

    with caplog.at_level(logging.WARNING):
        sm._free_disk_space()

    assert on_disk(sm) == {OLD}
    assert "only saved recordings remain" in caplog.text


def test_retention_never_deletes_saved(tmp_path, monkeypatch):
    sm = make_machine(tmp_path)
    set_retention(monkeypatch, 30)
    db.set_saved(OLD, True)

    sm._free_disk_space()

    # MID is past retention and unsaved; OLD is past retention but saved.
    assert on_disk(sm) == {OLD, NEW}


# --- API ----------------------------------------------------------------


def api_client(sm, monkeypatch):
    fake_state = types.ModuleType("catcam.state")
    fake_state.get_state_machine = lambda: sm
    monkeypatch.setitem(sys.modules, "catcam.state", fake_state)
    monkeypatch.delitem(sys.modules, "catcam.api.routes.recordings", raising=False)
    recordings = importlib.import_module("catcam.api.routes.recordings")
    app = FastAPI()
    app.include_router(recordings.router)
    return TestClient(app)


def test_toggle_endpoint_saves_and_unsaves(tmp_path, monkeypatch):
    client = api_client(make_machine(tmp_path), monkeypatch)

    saved = client.post(f"/recordings/{OLD}/saved", json={"saved": True})
    assert saved.status_code == 200
    assert saved.json()["saved"] is True
    assert saved.json()["id"] == OLD

    unsaved = client.post(f"/recordings/{OLD}/saved", json={"saved": False})
    assert unsaved.json()["saved"] is False


def test_toggle_endpoint_404s_for_unknown_recording(tmp_path, monkeypatch):
    client = api_client(make_machine(tmp_path), monkeypatch)
    assert client.post("/recordings/nope/saved", json={"saved": True}).status_code == 404


def test_list_endpoint_filters_saved(tmp_path, monkeypatch):
    client = api_client(make_machine(tmp_path), monkeypatch)
    client.post(f"/recordings/{MID}/saved", json={"saved": True})

    body = client.get("/recordings", params={"saved": "true"}).json()

    assert [r["id"] for r in body["recordings"]] == [MID]
    assert body["recordings"][0]["saved"] is True


def test_delete_endpoint_reports_skipped_saved(tmp_path, monkeypatch):
    sm = make_machine(tmp_path)
    client = api_client(sm, monkeypatch)
    client.post(f"/recordings/{MID}/saved", json={"saved": True})

    response = client.request("DELETE", "/recordings", json=[OLD, MID])

    assert response.json() == {"deleted": [OLD], "skipped": [MID]}
    assert on_disk(sm) == {MID, NEW}


# --- phase 4: a Pi that pushes to jupiter -------------------------------------


def set_upload(monkeypatch, *, delete_after_upload=False, keep_local_days=2):
    from catcam.state import machine
    from catcam.upload.config import UploadConfig

    cfg = UploadConfig(url="http://j", camera_id="c", delete_after_upload=delete_after_upload,
                       keep_local_days=keep_local_days)
    monkeypatch.setattr(machine, "load_upload_config", lambda: cfg)


def test_without_an_upload_block_cleanup_is_unchanged(tmp_path, monkeypatch):
    sm = make_machine(tmp_path)
    set_retention(monkeypatch, 1)  # OLD and MID are ancient, NEW is in 2099
    sm._free_disk_space()
    assert on_disk(sm) == {NEW}


def test_retention_waits_for_jupiter_on_a_pushing_pi(tmp_path, monkeypatch):
    sm = make_machine(tmp_path)
    set_retention(monkeypatch, 1)
    set_upload(monkeypatch)
    db.mark_uploaded(OLD, "stored", "x")

    sm._free_disk_space()

    assert on_disk(sm) == {MID, NEW}  # MID is old too, but jupiter hasn't got it


def test_delete_after_upload_frees_confirmed_clips_past_the_buffer(tmp_path, monkeypatch):
    sm = make_machine(tmp_path)
    set_retention(monkeypatch, 0)
    set_upload(monkeypatch, delete_after_upload=True, keep_local_days=2)
    db.mark_uploaded(OLD, "stored", "x")
    db.mark_uploaded(MID, "declined", "x")
    db.mark_uploaded(NEW, "stored", "x")  # dated 2099: inside the buffer

    sm._free_disk_space()

    assert on_disk(sm) == {NEW}


def test_rejected_clips_are_kept_by_delete_after_upload(tmp_path, monkeypatch):
    sm = make_machine(tmp_path)
    set_retention(monkeypatch, 0)
    set_upload(monkeypatch, delete_after_upload=True)
    db.mark_uploaded(OLD, "rejected", "x")

    sm._free_disk_space()

    assert OLD in on_disk(sm)


def test_low_disk_deletes_uploaded_clips_first_and_keeps_pending_ones(tmp_path, monkeypatch):
    sm = make_machine(tmp_path)
    set_retention(monkeypatch, 0)
    set_upload(monkeypatch)
    db.mark_uploaded(NEW, "stored", "x")
    from catcam.state import machine

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(machine.shutil, "disk_usage", lambda _p: usage(10, 10, 600 * 1_048_576))

    sm._free_disk_space()

    # NEW (uploaded) went first despite being newest; OLD and MID wait, since
    # 600 MB is above the 256 MB emergency floor.
    assert on_disk(sm) == {OLD, MID}


def test_the_emergency_floor_deletes_a_pending_clip_and_says_so(tmp_path, monkeypatch, caplog):
    sm = make_machine(tmp_path, ids=(OLD, MID))
    set_retention(monkeypatch, 0)
    set_upload(monkeypatch)
    from catcam.state import machine

    usage = namedtuple("usage", "total used free")
    calls = {"n": 0}

    def shrinking(_p):
        calls["n"] += 1
        return usage(10, 10, 100 * 1_048_576 if calls["n"] == 1 else 2_000 * 1_048_576)

    monkeypatch.setattr(machine.shutil, "disk_usage", shrinking)

    with caplog.at_level(logging.ERROR):
        sm._free_disk_space()

    assert on_disk(sm) == {MID}
    assert f"Deleting {OLD} before it was uploaded" in caplog.text


def test_rejected_clips_age_out_with_retention_on_a_pushing_pi(tmp_path, monkeypatch):
    sm = make_machine(tmp_path)
    set_retention(monkeypatch, 1)
    set_upload(monkeypatch)
    db.mark_uploaded(OLD, "rejected", "x")

    sm._free_disk_space()

    assert on_disk(sm) == {MID, NEW}  # OLD (rejected) aged out; MID still waits for jupiter
