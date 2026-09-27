from tests.helpers import isolated_config


def test_default_settings_include_five_second_preroll():
    from catcam.config.settings import Settings

    settings = Settings()

    assert settings.pre_record_seconds == 5
    assert settings.to_dict()["pre_record_seconds"] == 5
    assert settings.daily_resource_report_enabled is False
    assert settings.daily_resource_report_time == "23:55"


def test_update_accepts_valid_preroll_value(tmp_path, monkeypatch):
    from catcam.config import store
    from catcam.config.settings import Settings

    isolated_config(monkeypatch, tmp_path)
    settings = Settings()

    errors = settings.update({"pre_record_seconds": 10})

    assert errors == {}
    assert settings.pre_record_seconds == 10
    assert store.load()["settings"]["pre_record_seconds"] == 10


def test_update_casts_string_preroll_value_to_int(tmp_path, monkeypatch):
    from catcam.config import store
    from catcam.config.settings import Settings

    isolated_config(monkeypatch, tmp_path)
    settings = Settings()

    errors = settings.update({"pre_record_seconds": "10"})
    saved_pre_record_seconds = store.load()["settings"]["pre_record_seconds"]

    assert errors == {}
    assert settings.pre_record_seconds == 10
    assert isinstance(settings.pre_record_seconds, int)
    assert saved_pre_record_seconds == 10
    assert isinstance(saved_pre_record_seconds, int)


def test_update_rejects_invalid_preroll_value(tmp_path, monkeypatch):
    from catcam.config.settings import Settings

    isolated_config(monkeypatch, tmp_path)
    settings = Settings()

    errors = settings.update({"pre_record_seconds": 16})

    assert errors == {"pre_record_seconds": "Must be between 0 and 15"}
    assert settings.pre_record_seconds == 5


def test_update_accepts_daily_resource_report_settings(tmp_path, monkeypatch):
    from catcam.config import store
    from catcam.config.settings import Settings

    isolated_config(monkeypatch, tmp_path)
    settings = Settings()

    errors = settings.update(
        {
            "daily_resource_report_enabled": True,
            "daily_resource_report_time": "21:30",
        }
    )

    saved = store.load()["settings"]
    assert errors == {}
    assert settings.daily_resource_report_enabled is True
    assert settings.daily_resource_report_time == "21:30"
    assert saved["daily_resource_report_enabled"] is True
    assert saved["daily_resource_report_time"] == "21:30"


def test_update_rejects_invalid_daily_resource_report_time(tmp_path, monkeypatch):
    from catcam.config.settings import Settings

    isolated_config(monkeypatch, tmp_path)
    settings = Settings()

    errors = settings.update({"daily_resource_report_time": "25:99"})

    assert errors == {"daily_resource_report_time": "Must use HH:MM 24-hour time"}
    assert settings.daily_resource_report_time == "23:55"


def test_saved_settings_do_not_disturb_the_other_config_blocks(monkeypatch, tmp_path):
    """Saving from the UI must not wipe the password or the camera list."""
    from catcam.config import store
    from catcam.config.settings import Settings

    isolated_config(monkeypatch, tmp_path)
    store.save({
        "auth": {"username": "michael", "password": "s3cret"},
        "cameras": [{"id": "porch", "name": "Porch", "url": ""}],
        "settings": {},
    })

    Settings().update({"recording_duration": 45})

    document = store.load()
    assert document["auth"] == {"username": "michael", "password": "s3cret"}
    assert document["cameras"] == [{"id": "porch", "name": "Porch", "url": ""}]
    assert document["settings"]["recording_duration"] == 45


def test_inference_is_enabled_by_default():
    from catcam.config.settings import Settings

    assert Settings().inference_enabled is True
    assert Settings().to_dict()["inference_enabled"] is True


def test_update_persists_inference_toggle(tmp_path, monkeypatch):
    from catcam.config import store
    from catcam.config.settings import Settings, _load_settings

    isolated_config(monkeypatch, tmp_path)
    settings = Settings()

    errors = settings.update({"inference_enabled": False})

    assert errors == {}
    assert settings.inference_enabled is False
    assert store.load()["settings"]["inference_enabled"] is False
    assert _load_settings().inference_enabled is False


def test_get_settings_route_returns_settings(tmp_path, monkeypatch):
    from fastapi import FastAPI

    from catcam.api.routes import settings as settings_route
    from tests.helpers import loopback_client

    isolated_config(monkeypatch, tmp_path)
    app = FastAPI()
    app.include_router(settings_route.router)

    response = loopback_client(app).get("/settings")

    assert response.status_code == 200
    assert response.json()["inference_enabled"] is True
