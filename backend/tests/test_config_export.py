import json


def test_build_config_export_reads_saved_settings_and_cameras(tmp_path):
    from catcam.config.export import build_config_export

    settings_file = tmp_path / "settings.json"
    settings_file.write_text(json.dumps({"recording_duration": 45}))
    cameras_file = tmp_path / "cameras.json"
    cameras_file.write_text(
        json.dumps([{"id": "porch", "name": "Porch", "url": "http://porch"}])
    )

    payload = build_config_export(
        settings_file=settings_file,
        cameras_file=cameras_file,
        exported_at="2026-07-13T12:00:00+00:00",
    )

    assert payload == {
        "version": 1,
        "exported_at": "2026-07-13T12:00:00+00:00",
        "settings": {"recording_duration": 45},
        "cameras": [{"id": "porch", "name": "Porch", "url": "http://porch"}],
    }


def test_build_config_export_uses_defaults_when_files_are_missing(tmp_path):
    from catcam.config.export import build_config_export

    payload = build_config_export(
        settings_file=tmp_path / "missing-settings.json",
        cameras_file=tmp_path / "missing-cameras.json",
        exported_at="2026-07-13T12:00:00+00:00",
    )

    assert payload["settings"]["recording_duration"] == 30
    assert payload["cameras"] == []


def test_write_config_export_writes_json_file(tmp_path):
    from catcam.config.export import write_config_export

    output = tmp_path / "backup.json"
    write_config_export(
        output,
        settings_file=tmp_path / "missing-settings.json",
        cameras_file=tmp_path / "missing-cameras.json",
        exported_at="2026-07-13T12:00:00+00:00",
    )

    assert json.loads(output.read_text())["version"] == 1
