import asyncio

import httpx
import pytest

from catcam.archive.index import ArchiveIndex
from catcam.server.app import create_app
from tests.server_fakes import FakePi
from tests.test_server_app import CAMERAS, NOW, index_row, make_config

LOOPBACK = ("127.0.0.1", 4444)

# anyio's pytest plugin (already a dependency through httpx) runs these.
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


class _FromLoopback:
    """The allowlist needs a peer address; httpx's ASGITransport sets none."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            scope = dict(scope, client=LOOPBACK)
        await self.app(scope, receive, send)


@pytest.fixture
async def rig(tmp_path):
    """The server with its upstream httpx client pointed at a FakePi, both
    in-process over ASGITransport. The browser side is another AsyncClient
    over the server app."""
    config = make_config(tmp_path)
    pi = FakePi("venus")
    app = create_app(config, CAMERAS)
    pi_transport = httpx.ASGITransport(app=pi)
    # Stand in for the lifespan: the relay reads app.state.http.
    app.state.http = httpx.AsyncClient(transport=pi_transport, base_url="http://venus:8000")
    with ArchiveIndex(config.db_path) as index:
        index.upsert(index_row("venus", NOW))
        index.record_success("venus", NOW.isoformat(timespec="seconds"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_FromLoopback(app)), base_url="http://jupiter:8100") as browser:
        yield browser, pi, app
    await app.state.http.aclose()


async def test_stream_passes_bytes_and_boundary_through(rig):
    browser, pi, _ = rig
    pi.frames = 3

    async with browser.stream("GET", "/cameras/venus/stream?t=1") as response:
        assert response.status_code == 200
        assert response.headers["content-type"] == "multipart/x-mixed-replace; boundary=frame"
        body = b"".join([chunk async for chunk in response.aiter_bytes()])

    assert body.count(b"--frame\r\n") == 3
    assert b"Content-Type: image/jpeg" in body
    assert pi.stream_opened == 1
    assert pi.open_streams == 0


async def test_one_upstream_per_viewer_and_each_closes_on_its_own(rig):
    """Two browsers mean two upstream connections, and each upstream closes
    when its own browser's stream ends, independently of the other.

    The streams are bounded here because httpx's in-process ASGITransport
    runs the server to completion inside the request; an endless upstream
    would never let the browser side return. A real socket is simply
    dropped by the browser, and the relay's `finally` closes the upstream
    (open_streams going back to 0 below is that path).
    """
    browser, pi, _ = rig
    pi.frames = 40  # ~0.2 s each at the fake's pace

    async def view():
        async with browser.stream("GET", "/cameras/venus/stream") as response:
            async for _ in response.aiter_bytes():
                pass

    a = asyncio.create_task(view())
    await asyncio.sleep(0.03)
    b = asyncio.create_task(view())
    await a
    # a finished first; b is still streaming on its own upstream.
    assert pi.open_streams == 1 and pi.viewer_count == 1
    await b
    assert pi.open_streams == 0 and pi.viewer_count == 0
    # Two browsers, two upstreams: no shared fan-out. (The in-process ASGI
    # transport serialises the two requests, so their *overlap* can't be
    # observed here; the count and the independent closes are the proof.)
    assert pi.stream_opened == 2


async def test_stream_stop_is_forwarded(rig):
    browser, pi, _ = rig
    pi.viewer_count = 1

    response = await browser.post("/cameras/venus/stream/stop")

    assert response.status_code == 200
    assert pi.stop_calls == 1 and pi.viewer_count == 0


async def test_snapshot_status_settings_and_start_are_relayed(rig):
    browser, pi, _ = rig

    snap = await browser.get("/cameras/venus/snapshot")
    assert snap.status_code == 200 and snap.headers["content-type"] == "image/jpeg" and len(snap.content) == 512

    status = (await browser.get("/cameras/venus/status")).json()
    assert status["mode"] == "monitoring" and status["recording_count"] == 7
    assert status["archive"] == {"clips": 1, "last_sync_at": NOW.isoformat(timespec="seconds")}

    assert (await browser.get("/cameras/venus/settings")).json()["recording_duration"] == 30
    patched = await browser.patch("/cameras/venus/settings", json={"recording_duration": 45})
    assert patched.status_code == 200 and patched.json()["recording_duration"] == 45
    assert pi.settings["recording_duration"] == 45

    assert (await browser.post("/cameras/venus/recordings/start")).status_code == 202
    assert (await browser.get("/cameras/venus/resources/summary")).json()["generated_at"] == "now"
    assert (await browser.get("/cameras/venus/resources/daily-report")).json()["date"] == "2026-10-29"


async def test_saved_stays_on_jupiter(rig):
    browser, pi, _ = rig

    response = await browser.post("/cameras/venus/recordings/" + NOW.strftime("%Y-%m-%d_%H-%M-%S") + "/saved", json={"saved": True})

    assert response.status_code == 200
    assert pi.saved == []


async def test_delete_is_forwarded_to_the_pi(rig):
    browser, pi, app = rig
    from catcam.server.relay import forward_delete

    app.state.forward_delete = lambda camera, ids: forward_delete(app.state.http, camera, ids)
    rid = NOW.strftime("%Y-%m-%d_%H-%M-%S")

    response = await browser.request("DELETE", "/cameras/venus/recordings", json=[rid])

    assert response.status_code == 200 and response.json()["deleted"] == [rid]
    assert pi.deleted == [[rid]]


async def test_unreachable_pi_is_502_but_archive_routes_still_work(rig):
    browser, pi, _ = rig
    pi.offline = True

    for path in ("/cameras/venus/status", "/cameras/venus/snapshot", "/cameras/venus/settings", "/cameras/venus/stream"):
        response = await browser.get(path)
        assert response.status_code == 502, path
        assert response.json() == {"error": "Venus is unreachable"}

    listing = await browser.get("/cameras/venus/recordings")
    assert listing.status_code == 200 and len(listing.json()["recordings"]) == 1


async def test_unknown_camera_is_404_on_relayed_routes(rig):
    browser, _, _ = rig
    assert (await browser.get("/cameras/nope/stream")).status_code == 404
    assert (await browser.get("/cameras/nope/status")).status_code == 404


async def test_relayed_status_carries_the_archive_role(rig):
    """The per-camera view decides whether delete applies from *this*
    status, so it must say it's the archive."""
    browser, _, _ = rig
    body = (await browser.get("/cameras/venus/status")).json()
    assert body["role"] == "archive"


async def test_pi_dying_mid_stream_ends_the_body_without_a_traceback(rig, caplog):
    """A Pi killed mid-stream raises out of aiter_bytes(). The relay's body
    generator must end the browser's stream cleanly and still close the
    upstream once.

    Driven directly: httpx's in-process ASGITransport buffers the whole
    upstream reply, so a fake that dies mid-stream surfaces as a connect
    error, never as a mid-body one. The reviewer verified the real-socket
    path separately; this pins the generator's handling of it.
    """
    import logging

    from catcam.server import relay

    class DyingUpstream:
        status_code = 200
        headers = {"content-type": "multipart/x-mixed-replace; boundary=frame"}

        async def aiter_bytes(self):
            yield b"--frame\r\n"
            raise httpx.ReadError("pi died")

    class UpstreamCM:
        exits = 0

        async def __aexit__(self, *exc):
            self.exits += 1

    cm = UpstreamCM()
    camera = {"id": "venus", "name": "Venus"}
    with caplog.at_level(logging.INFO):
        chunks = [c async for c in relay._stream_body(camera, DyingUpstream(), cm)]

    assert chunks == [b"--frame\r\n"]
    assert cm.exits == 1
    assert any("stream from the camera ended" in r.getMessage() for r in caplog.records)
    assert not any(r.exc_info for r in caplog.records)
