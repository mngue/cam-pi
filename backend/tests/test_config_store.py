import json
import os

from catcam.config import store
from tests.helpers import isolated_config


def test_load_returns_defaults_when_no_file_exists(monkeypatch, tmp_path):
    isolated_config(monkeypatch, tmp_path)

    assert store.load() == {
        "auth": {"username": "admin", "password": ""},
        "cameras": [],
        "settings": {},
    }


def test_save_then_load_round_trips(monkeypatch, tmp_path):
    isolated_config(monkeypatch, tmp_path)
    document = {
        "auth": {"username": "michael", "password": "s3cret"},
        "cameras": [{"id": "porch", "name": "Porch", "url": "http://porch"}],
        "settings": {"recording_duration": 45},
    }

    store.save(document)

    assert store.load() == document


def test_saved_file_is_not_world_readable(monkeypatch, tmp_path):
    """The file holds the camera password."""
    config_file = isolated_config(monkeypatch, tmp_path)

    store.save(store.default_document())

    assert os.stat(config_file).st_mode & 0o077 == 0


def test_failed_write_leaves_the_previous_file_intact(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)
    store.save({"auth": {"username": "admin", "password": "keep-me"}, "cameras": [], "settings": {}})

    def boom(src, dst):
        raise OSError("no space left on device")

    monkeypatch.setattr(store.os, "replace", boom)
    store.save(store.default_document())

    assert json.loads(config_file.read_text())["auth"]["password"] == "keep-me"
    assert list(tmp_path.glob("*.tmp")) == []


def test_malformed_file_falls_back_to_defaults(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)
    config_file.write_text("{not json")

    assert store.load() == store.default_document()


def test_non_object_file_falls_back_to_defaults(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)
    config_file.write_text('["a list"]')

    assert store.load() == store.default_document()


def test_missing_username_defaults_to_admin(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)
    config_file.write_text(json.dumps({"auth": {"password": "s3cret"}}))

    assert store.load()["auth"] == {"username": "admin", "password": "s3cret"}


def test_non_string_username_falls_back_to_admin(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)
    config_file.write_text(json.dumps({"auth": {"username": 5, "password": "s3cret"}}))

    assert store.load()["auth"] == {"username": "admin", "password": "s3cret"}


def test_non_string_password_falls_back_to_empty(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)
    config_file.write_text(json.dumps({"auth": {"username": "michael", "password": {"nested": "object"}}}))

    assert store.load()["auth"] == {"username": "michael", "password": ""}


def test_migration_folds_legacy_files_into_one_document(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)
    store.LEGACY_SETTINGS_FILE.write_text(json.dumps({"recording_duration": 45}))
    store.LEGACY_CAMERAS_FILE.write_text(json.dumps([{"id": "porch", "name": "Porch", "url": ""}]))
    monkeypatch.setenv("CAMERA_USER", "michael")
    monkeypatch.setenv("CAMERA_PASS", "from-env")

    document = store.load()

    assert document["settings"] == {"recording_duration": 45}
    assert document["cameras"] == [{"id": "porch", "name": "Porch", "url": ""}]
    assert document["auth"] == {"username": "michael", "password": "from-env"}
    assert config_file.exists()


def test_migration_renames_the_legacy_files(monkeypatch, tmp_path):
    isolated_config(monkeypatch, tmp_path)
    store.LEGACY_SETTINGS_FILE.write_text("{}")
    store.LEGACY_CAMERAS_FILE.write_text("[]")

    store.load()

    assert not store.LEGACY_SETTINGS_FILE.exists()
    assert not store.LEGACY_CAMERAS_FILE.exists()
    assert (tmp_path / "settings.json.migrated").exists()
    assert (tmp_path / "cameras.json.migrated").exists()


def test_migration_does_not_run_twice(monkeypatch, tmp_path):
    """A live config must never be overwritten by a stale legacy file."""
    isolated_config(monkeypatch, tmp_path)
    store.save({"auth": {"username": "admin", "password": "live"}, "cameras": [], "settings": {}})
    store.LEGACY_SETTINGS_FILE.write_text(json.dumps({"recording_duration": 99}))

    document = store.load()

    assert document["auth"]["password"] == "live"
    assert document["settings"] == {}
    assert store.LEGACY_SETTINGS_FILE.exists()


def test_migration_with_no_legacy_files_writes_defaults(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)

    store.load()

    assert json.loads(config_file.read_text()) == store.default_document()


def test_config_file_is_isolated_by_default_without_calling_isolated_config(tmp_path):
    """A test that never mentions the store must still be unable to touch the
    real backend/config.json.

    This deliberately does not call isolated_config() itself: it relies only
    on the autouse fixture in conftest.py, which must repoint store.CONFIG_FILE
    (and the legacy paths) at this same test's tmp_path before the test body
    runs. If that fixture is ever removed or narrowed, store.CONFIG_FILE
    reverts to the real backend/config.json path and this assertion fails.
    """
    assert store.CONFIG_FILE.resolve().is_relative_to(tmp_path.resolve())
    assert store.LEGACY_SETTINGS_FILE.resolve().is_relative_to(tmp_path.resolve())
    assert store.LEGACY_CAMERAS_FILE.resolve().is_relative_to(tmp_path.resolve())
    assert not store.CONFIG_FILE.resolve().is_relative_to(store.BACKEND_DIR.resolve())
