import json

from catcam.config import store
from catcam.upload.config import UploadConfig, load_upload_config, parse_upload_config


def test_absent_or_disabled_means_none():
    assert parse_upload_config({}) is None
    assert parse_upload_config({"upload": {"enabled": False, "url": "u", "camera_id": "c"}}) is None
    assert parse_upload_config({"upload": "yes"}) is None


def test_defaults_and_trailing_slash():
    cfg = parse_upload_config({"upload": {"enabled": True, "url": "http://jupiter:8100/", "camera_id": "venus"}})
    assert cfg == UploadConfig(url="http://jupiter:8100", camera_id="venus", delete_after_upload=False, keep_local_days=2)


def test_a_broken_block_is_logged_and_off(caplog):
    with caplog.at_level("ERROR"):
        assert parse_upload_config({"upload": {"enabled": True, "url": "http://j"}}) is None
        assert parse_upload_config({"upload": {"enabled": True, "url": "http://j", "camera_id": "c", "keep_local_days": -1}}) is None
    assert "uploads are off" in caplog.text


def test_loads_from_config_json_and_survives_a_settings_save(tmp_path):
    store.CONFIG_FILE.write_text(json.dumps({
        "cameras": [], "settings": {},
        "upload": {"enabled": True, "url": "http://jupiter:8100", "camera_id": "pi4cam", "delete_after_upload": True},
    }))
    assert load_upload_config().delete_after_upload is True
    doc = store.load()
    doc["settings"]["recording_duration"] = 15
    store.save(doc)
    assert load_upload_config().camera_id == "pi4cam"
