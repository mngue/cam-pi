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
