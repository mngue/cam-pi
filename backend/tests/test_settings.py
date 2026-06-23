import json


def test_default_settings_include_five_second_preroll():
    from catcam.config.settings import Settings

    settings = Settings()

    assert settings.pre_record_seconds == 5
    assert settings.to_dict()["pre_record_seconds"] == 5
    assert settings.daily_resource_report_enabled is False
    assert settings.daily_resource_report_time == "23:55"


def test_update_accepts_valid_preroll_value(tmp_path, monkeypatch):
    from catcam.config import settings as settings_module
    from catcam.config.settings import Settings

    settings_file = tmp_path / "settings.json"
    monkeypatch.setattr(settings_module, "SETTINGS_FILE", settings_file)
    settings = Settings()

    errors = settings.update({"pre_record_seconds": 10})

    assert errors == {}
    assert settings.pre_record_seconds == 10
    assert json.loads(settings_file.read_text())["pre_record_seconds"] == 10


def test_update_casts_string_preroll_value_to_int(tmp_path, monkeypatch):
    from catcam.config import settings as settings_module
    from catcam.config.settings import Settings

    settings_file = tmp_path / "settings.json"
    monkeypatch.setattr(settings_module, "SETTINGS_FILE", settings_file)
    settings = Settings()

    errors = settings.update({"pre_record_seconds": "10"})
    saved_pre_record_seconds = json.loads(settings_file.read_text())[
        "pre_record_seconds"
    ]

    assert errors == {}
    assert settings.pre_record_seconds == 10
    assert isinstance(settings.pre_record_seconds, int)
    assert saved_pre_record_seconds == 10
    assert isinstance(saved_pre_record_seconds, int)


def test_update_rejects_invalid_preroll_value(tmp_path, monkeypatch):
    from catcam.config import settings as settings_module
    from catcam.config.settings import Settings

    monkeypatch.setattr(settings_module, "SETTINGS_FILE", tmp_path / "settings.json")
    settings = Settings()

    errors = settings.update({"pre_record_seconds": 16})

    assert errors == {"pre_record_seconds": "Must be between 0 and 15"}
    assert settings.pre_record_seconds == 5


def test_update_accepts_daily_resource_report_settings(tmp_path, monkeypatch):
    from catcam.config import settings as settings_module
    from catcam.config.settings import Settings

    settings_file = tmp_path / "settings.json"
    monkeypatch.setattr(settings_module, "SETTINGS_FILE", settings_file)
    settings = Settings()

    errors = settings.update(
        {
            "daily_resource_report_enabled": True,
            "daily_resource_report_time": "21:30",
        }
    )

    saved = json.loads(settings_file.read_text())
    assert errors == {}
    assert settings.daily_resource_report_enabled is True
    assert settings.daily_resource_report_time == "21:30"
    assert saved["daily_resource_report_enabled"] is True
    assert saved["daily_resource_report_time"] == "21:30"


def test_update_rejects_invalid_daily_resource_report_time(tmp_path, monkeypatch):
    from catcam.config import settings as settings_module
    from catcam.config.settings import Settings

    monkeypatch.setattr(settings_module, "SETTINGS_FILE", tmp_path / "settings.json")
    settings = Settings()

    errors = settings.update({"daily_resource_report_time": "25:99"})

    assert errors == {"daily_resource_report_time": "Must use HH:MM 24-hour time"}
    assert settings.daily_resource_report_time == "23:55"
