from pathlib import Path


def test_backend_root_has_no_application_python_modules():
    backend_root = Path(__file__).parent.parent
    root_python_files = sorted(path.name for path in backend_root.glob("*.py"))
    assert root_python_files == []


def test_public_config_exports_settings():
    from catcam.config.settings import Settings

    settings = Settings()
    assert settings.recording_duration > 0


def test_public_state_facade_exports_state_types():
    from catcam.state import CameraState

    assert CameraState.MONITORING.value == "monitoring"
