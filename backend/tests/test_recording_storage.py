import pytest

from catcam.recordings import storage


def test_directory_size_matches_recording_indexing_depth(tmp_path):
    rec_dir = tmp_path / "2026-06-23_10-00-00"
    frames_dir = rec_dir / "frames"
    nested_dir = frames_dir / "nested"
    nested_dir.mkdir(parents=True)
    (rec_dir / "video.mp4").write_bytes(b"video")
    (frames_dir / "frame.jpg").write_bytes(b"frame")
    (nested_dir / "ignored.jpg").write_bytes(b"ignored")

    assert storage.directory_size(rec_dir) == len(b"video") + len(b"frame")


def test_remove_recording_dir_raises_when_removal_fails(monkeypatch, tmp_path):
    rec_dir = tmp_path / "2026-06-23_10-00-00"
    rec_dir.mkdir()

    def fail_remove(path):
        raise OSError("permission denied")

    monkeypatch.setattr(storage.shutil, "rmtree", fail_remove)

    with pytest.raises(OSError, match="permission denied"):
        storage.remove_recording_dir(rec_dir)
