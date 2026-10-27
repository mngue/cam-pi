from datetime import datetime, timedelta, timezone

import httpx
import pytest

from catcam.archive.client import NodeClient, ShortDownload, make_http_client
from tests.archive_fakes import FakeNode, node_with_clips


def client_for(node: FakeNode) -> NodeClient:
    return NodeClient("http://fake", node.client())


def test_iter_recordings_follows_the_before_cursor_across_pages():
    node = node_with_clips(7)
    client = client_for(node)

    rows = list(client.iter_recordings(page_size=3))

    assert [r["id"] for r in rows] == sorted(node.rows, reverse=True)
    listing = [r for r in node.requests if r.startswith("/recordings?")]
    assert len(listing) == 3
    # The cursor is the last timestamp of the previous page, escaped.
    assert "before=2026-10-27T11%3A00%3A00-05%3A00" in listing[1]


def test_iter_recordings_keeps_a_positive_offset_intact():
    node = FakeNode(tz=timezone(timedelta(hours=1)))
    start = datetime(2026, 6, 1, 9, 0, 0, tzinfo=node.tz)
    for index in range(3):
        node.add(start - timedelta(minutes=index))
    client = client_for(node)

    rows = list(client.iter_recordings(page_size=2))

    assert len(rows) == 3
    assert rows[0]["timestamp"].endswith("+01:00")
    assert "before=2026-06-01T08%3A59%3A00%2B01%3A00" in node.requests[-1]


def test_iter_recordings_can_filter_saved():
    node = node_with_clips(4)
    saved_id = sorted(node.rows)[0]
    node.rows[saved_id]["saved"] = True

    rows = list(client_for(node).iter_recordings(page_size=10, saved=True))

    assert [r["id"] for r in rows] == [saved_id]


def test_status_raises_when_the_node_is_off():
    node = FakeNode()
    node.offline = True

    with pytest.raises(httpx.ConnectError):
        client_for(node).status()


def test_download_writes_the_file_atomically(tmp_path):
    node = node_with_clips(1)
    rid = next(iter(node.rows))
    dest = tmp_path / rid / "video.mp4"

    written = client_for(node).download(f"/recordings/{rid}", dest)

    assert written == 4096
    assert dest.read_bytes() == node.files[rid]["video.mp4"]
    assert not dest.with_name("video.mp4.part").exists()


def test_download_returns_none_on_404_and_leaves_nothing(tmp_path):
    node = node_with_clips(1)
    dest = tmp_path / "gone" / "video.mp4"

    assert client_for(node).download("/recordings/2020-01-01_00-00-00", dest) is None
    assert not dest.exists()
    assert not dest.with_name("video.mp4.part").exists()


def test_short_download_raises_and_leaves_nothing(tmp_path):
    node = node_with_clips(1)
    rid = next(iter(node.rows))
    node.truncate.add(f"/recordings/{rid}")
    dest = tmp_path / rid / "video.mp4"

    with pytest.raises(ShortDownload):
        client_for(node).download(f"/recordings/{rid}", dest)

    assert not dest.exists()
    assert not dest.with_name("video.mp4.part").exists()


def test_detections_returns_none_until_analyzed():
    node = FakeNode()
    rid = node.add(datetime(2026, 10, 27, 10, 0, 0), analyzed=False)
    client = client_for(node)

    assert client.detections(rid) is None

    node.analyze(rid, has_cat=True)
    payload = client.detections(rid)
    assert payload["has_cat"] is True
    assert payload["frames"][0]["thumbnail"] == "00000.jpg"


def test_make_http_client_sets_the_timeout():
    with make_http_client() as http:
        assert http.timeout.read == 60.0
        assert http.timeout.connect == 10.0
