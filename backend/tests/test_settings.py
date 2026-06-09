import json


def test_default_settings_include_five_second_preroll():
    from settings import Settings

    settings = Settings()

    assert settings.pre_record_seconds == 5
    assert settings.to_dict()["pre_record_seconds"] == 5


def test_update_accepts_valid_preroll_value(tmp_path, monkeypatch):
    import settings as settings_module
    from settings import Settings

    settings_file = tmp_path / "settings.json"
    monkeypatch.setattr(settings_module, "SETTINGS_FILE", settings_file)
    settings = Settings()

    errors = settings.update({"pre_record_seconds": 10})

    assert errors == {}
    assert settings.pre_record_seconds == 10
    assert json.loads(settings_file.read_text())["pre_record_seconds"] == 10


def test_update_rejects_invalid_preroll_value(tmp_path, monkeypatch):
    import settings as settings_module
    from settings import Settings

    monkeypatch.setattr(settings_module, "SETTINGS_FILE", tmp_path / "settings.json")
    settings = Settings()

    errors = settings.update({"pre_record_seconds": 16})

    assert errors == {"pre_record_seconds": "Must be between 0 and 15"}
    assert settings.pre_record_seconds == 5
