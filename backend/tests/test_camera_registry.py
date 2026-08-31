from catcam.config import store
from catcam.config.camera_registry import load_cameras
from tests.helpers import isolated_config


def test_no_configured_cameras_means_single_camera_node(monkeypatch, tmp_path):
    isolated_config(monkeypatch, tmp_path)

    assert load_cameras() == []


def test_configured_cameras_come_from_the_store(monkeypatch, tmp_path):
    isolated_config(monkeypatch, tmp_path)
    cameras = [
        {"id": "porch", "name": "Porch", "url": "http://porch:8000"},
        {"id": "pi4cam", "name": "Cat Cam", "url": ""},
    ]
    document = store.default_document()
    document["cameras"] = cameras
    store.save(document)

    assert load_cameras() == cameras
