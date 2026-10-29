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


def test_archive_package_does_not_import_the_camera_stack():
    """catcam.archive runs on jupiter, where there is no picamera2 and no
    state machine. Check in a subprocess so an earlier test's imports can't
    mask a stray dependency."""
    import subprocess
    import sys

    code = (
        "import sys, catcam.archive, catcam.archive.config; "
        "bad = sorted(m for m in sys.modules if m.startswith(('catcam.camera', 'catcam.state'))); "
        "print(bad)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=Path(__file__).parent.parent,
        check=True,
    )
    assert result.stdout.strip() == "[]"


def test_server_package_does_not_import_the_camera_stack():
    """catcam.server runs on jupiter: no picamera2, no state machine."""
    import subprocess
    import sys

    code = (
        "import os, sys, tempfile, json; d = tempfile.mkdtemp(); "
        "open(os.path.join(d, 'config.json'), 'w').write(json.dumps({'cameras': [], 'archive': {}})); "
        "os.environ['CATCAM_DATA_DIR'] = d; "
        "import catcam.server.app; "
        "print(sorted(m for m in sys.modules if m.startswith(('catcam.camera', 'catcam.state'))))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=Path(__file__).parent.parent,
        check=True,
    )
    assert result.stdout.strip() == "[]"
