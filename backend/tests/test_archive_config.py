import json
from pathlib import Path

import pytest

from catcam.archive import config as archive_config
from catcam.archive.config import ArchiveConfigError, GIB, data_dir, load_archive_config
from catcam.config import store


@pytest.fixture
def data(monkeypatch, tmp_path):
    """Point the archive (and the store, for the round-trip test) at tmp_path."""
    monkeypatch.setenv("CATCAM_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    monkeypatch.setattr(store, "CONFIG_FILE", tmp_path / "config.json")
    return tmp_path


def write(path: Path, document) -> None:
    path.joinpath("config.json").write_text(json.dumps(document))


def test_data_dir_defaults_to_backend(monkeypatch):
    monkeypatch.delenv("CATCAM_DATA_DIR", raising=False)
    assert data_dir() == archive_config.BACKEND_DIR
    assert data_dir().joinpath("catcam").is_dir()


def test_data_dir_follows_the_env_var(data):
    assert data_dir() == data


def test_empty_archive_block_gives_defaults(data):
    write(data, {"cameras": [], "archive": {}, "settings": {}})

    config, cameras = load_archive_config()

    assert config.data_dir == data
    assert config.clips_dir == data / "clips"
    assert config.db_path == data / "archive.db"
    assert config.lock_path == data / "archive.lock"
    assert config.alert_state_path == data / "alert-state.json"
    assert config.max_age_days == 30
    assert config.max_bytes == 100 * GIB
    assert config.min_free_bytes == 20 * GIB
    assert config.analysis_grace_seconds == 900
    assert config.page_size == 200
    assert config.alert_after_hours == 6
    assert config.ntfy_topic == ""
    assert cameras == []


def test_overrides_are_applied(data):
    write(
        data,
        {
            "archive": {
                "clips_dir": "/mnt/data/catcam/clips",
                "max_age_days": 45,
                "max_bytes": 5,
                "min_free_bytes": 6,
                "analysis_grace_seconds": 0,
                "page_size": 50,
                "alert_after_hours": 12,
            }
        },
    )

    config, _ = load_archive_config()

    assert config.clips_dir == Path("/mnt/data/catcam/clips")
    assert config.max_age_days == 45
    assert config.max_bytes == 5
    assert config.min_free_bytes == 6
    assert config.analysis_grace_seconds == 0
    assert config.page_size == 50
    assert config.alert_after_hours == 12


def test_missing_file_raises(data):
    with pytest.raises(ArchiveConfigError, match="does not exist"):
        load_archive_config()


def test_corrupt_file_raises(data):
    data.joinpath("config.json").write_text("{not json")

    with pytest.raises(ArchiveConfigError, match="not valid JSON"):
        load_archive_config()


def test_non_object_file_raises(data):
    data.joinpath("config.json").write_text("[1, 2]")

    with pytest.raises(ArchiveConfigError, match="JSON object"):
        load_archive_config()


def test_missing_archive_block_raises(data):
    write(data, {"cameras": [], "settings": {}})

    with pytest.raises(ArchiveConfigError, match='no "archive" block'):
        load_archive_config()


def test_bad_setting_type_raises(data):
    write(data, {"archive": {"max_age_days": "30"}})

    with pytest.raises(ArchiveConfigError, match="max_age_days"):
        load_archive_config()


def test_unknown_archive_key_is_ignored(data):
    write(data, {"archive": {"max_age_dayz": 1}})

    config, _ = load_archive_config()

    assert config.max_age_days == 30


def test_cameras_without_a_url_are_dropped(data):
    write(
        data,
        {
            "archive": {},
            "cameras": [
                {"id": "venus", "name": "Venus", "url": "http://venus:8000"},
                {"id": "jupiter", "name": "jupiter", "url": ""},
                {"id": "", "name": "nameless", "url": "http://x:8000"},
                "junk",
            ],
        },
    )

    _, cameras = load_archive_config()

    assert cameras == [{"id": "venus", "name": "Venus", "url": "http://venus:8000"}]


def test_ntfy_topic_comes_from_settings_then_env(data, monkeypatch):
    write(data, {"archive": {}, "settings": {"ntfy_topic": "from-settings"}})
    monkeypatch.setenv("NTFY_TOPIC", "from-env")
    assert load_archive_config()[0].ntfy_topic == "from-settings"

    write(data, {"archive": {}, "settings": {}})
    assert load_archive_config()[0].ntfy_topic == "from-env"


def test_store_round_trip_keeps_the_archive_block(data):
    """Phase 2 runs the Settings modal against this same file; its save must
    not drop the block the archive depends on."""
    write(data, {"cameras": [], "archive": {"max_age_days": 7}, "settings": {}})

    document = store.load(migrate=False)
    document["settings"]["recording_duration"] = 45
    store.save(document)

    config, _ = load_archive_config()
    assert config.max_age_days == 7
