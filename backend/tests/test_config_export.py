import json

from catcam.config import store
from tests.helpers import isolated_config


def test_export_reads_settings_and_cameras_from_the_store(monkeypatch, tmp_path):
    from catcam.config.export import build_config_export

    isolated_config(monkeypatch, tmp_path)
    store.save({
        "auth": {"username": "michael", "password": "s3cret"},
        "cameras": [{"id": "porch", "name": "Porch", "url": "http://porch"}],
        "settings": {"recording_duration": 45},
    })

    payload = build_config_export(exported_at="2026-07-13T12:00:00+00:00")

    assert payload == {
        "version": 1,
        "exported_at": "2026-07-13T12:00:00+00:00",
        "settings": {"recording_duration": 45},
        "cameras": [{"id": "porch", "name": "Porch", "url": "http://porch"}],
    }


def test_export_never_contains_the_password(monkeypatch, tmp_path):
    """Backups get copied around; the credential must not ride along."""
    from catcam.config.export import build_config_export

    isolated_config(monkeypatch, tmp_path)
    store.save({
        "auth": {"username": "michael", "password": "s3cret"},
        "cameras": [],
        "settings": {},
    })

    payload = build_config_export(exported_at="2026-07-13T12:00:00+00:00")

    assert "auth" not in payload
    assert "s3cret" not in json.dumps(payload)


def test_export_uses_settings_defaults_when_nothing_is_configured(monkeypatch, tmp_path):
    from catcam.config.export import build_config_export

    isolated_config(monkeypatch, tmp_path)

    payload = build_config_export(exported_at="2026-07-13T12:00:00+00:00")

    assert payload["settings"]["recording_duration"] == 30
    assert payload["cameras"] == []


def test_export_does_not_run_the_migration(monkeypatch, tmp_path):
    """`make export-config` may run as another user, even under sudo.

    Migrating there would write a root-owned config.json the service user
    cannot read, and rename the legacy files out from under it.
    """
    from catcam.config.export import build_config_export

    config_file = isolated_config(monkeypatch, tmp_path)
    store.LEGACY_SETTINGS_FILE.write_text(json.dumps({"recording_duration": 45}))
    store.LEGACY_CAMERAS_FILE.write_text(json.dumps([{"id": "porch", "name": "Porch", "url": ""}]))

    build_config_export(exported_at="2026-07-13T12:00:00+00:00")

    assert not config_file.exists()
    assert store.LEGACY_SETTINGS_FILE.exists()
    assert store.LEGACY_CAMERAS_FILE.exists()


def test_write_config_export_writes_json_file(monkeypatch, tmp_path):
    from catcam.config.export import write_config_export

    isolated_config(monkeypatch, tmp_path)
    output = tmp_path / "backup.json"

    write_config_export(output, exported_at="2026-07-13T12:00:00+00:00")

    assert json.loads(output.read_text())["version"] == 1
