import sys
from pathlib import Path

import pytest

# Ensure backend/ package modules are importable when pytest runs from backend/.
sys.path.insert(0, str(Path(__file__).parent.parent))


@pytest.fixture(autouse=True)
def _isolate_config_store(monkeypatch, tmp_path):
    """Never let a test touch the real backend/config.json (or legacy files).

    catcam.config.store.load() runs a one-time, irreversible migration that
    renames backend/settings.json and backend/cameras.json to *.migrated and
    writes backend/config.json. On a Pi (and on a dev machine running the
    service out of this checkout) those are the live config files, holding the
    real camera registry and settings. This fixture points the store at a fresh
    tmp_path for every test so a test that forgets to isolate explicitly
    cannot re-arm that migration against real files. Tests that call
    tests.helpers.isolated_config() on top of this just repoint it to their
    own tmp_path, which remains correct and redundant-safe.
    """
    from catcam.config import store

    monkeypatch.setattr(store, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(store, "LEGACY_SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(store, "LEGACY_CAMERAS_FILE", tmp_path / "cameras.json")
