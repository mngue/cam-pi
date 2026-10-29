import re

import pytest

from catcam.archive.__main__ import main
from catcam.archive.tokens import camera_for_token, hash_token, new_token

TOKEN = "tok-" + "a" * 40
CAMERAS = {
    "venus": {"id": "venus", "upload_token_sha256": hash_token(TOKEN)},
    "pi4cam": {"id": "pi4cam", "upload_token_sha256": hash_token("other")},
    "officepi": {"id": "officepi"},
}


@pytest.mark.parametrize(
    "camera_id, header",
    [
        ("venus", None),
        ("venus", ""),
        ("venus", TOKEN),  # no scheme
        ("venus", "Basic " + TOKEN),
        ("venus", "Bearer "),
        ("venus", "Bearer wrong"),
        ("pi4cam", "Bearer " + TOKEN),  # venus's token for pi4cam's path
        ("officepi", "Bearer " + TOKEN),  # a camera with no hash
        ("nope", "Bearer " + TOKEN),
    ],
)
def test_refused(camera_id, header):
    assert camera_for_token(CAMERAS, camera_id, header) is None


def test_accepted_case_insensitive_scheme_and_hash():
    cameras = {"venus": {"id": "venus", "upload_token_sha256": hash_token(TOKEN).upper()}}
    assert camera_for_token(cameras, "venus", "bearer " + TOKEN)["id"] == "venus"


def test_new_tokens_differ():
    assert new_token() != new_token()


def test_cli_prints_a_token_whose_hash_it_prints(monkeypatch, tmp_path, capsys):
    import json

    monkeypatch.setenv("CATCAM_DATA_DIR", str(tmp_path))
    tmp_path.joinpath("config.json").write_text(json.dumps({
        "cameras": [{"id": "venus", "name": "Venus", "url": "http://venus:8000"}], "archive": {},
    }))

    assert main(["token", "venus"]) == 0
    out = capsys.readouterr().out
    token = out.split("(shown once):\n  ")[1].split("\n")[0]
    digest = re.search(r'"upload_token_sha256": "([0-9a-f]{64})"', out).group(1)
    assert hash_token(token) == digest
    assert not tmp_path.joinpath("archive.db").exists()

    assert main(["token", "nope"]) == 1
