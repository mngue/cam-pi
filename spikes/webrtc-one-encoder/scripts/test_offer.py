#!/usr/bin/env python3
import json
import sys
import time
import urllib.request

OFFER_SDP = """v=0
o=- 123456789 2 IN IP4 127.0.0.1
s=-
t=0 0
a=group:BUNDLE 0 1
a=extmap-allow-mixed
a=msid-semantic: WMS
m=video 9 UDP/TLS/RTP/SAVPF 96
c=IN IP4 0.0.0.0
a=rtcp:9 IN IP4 0.0.0.0
a=ice-ufrag:4ZcD
a=ice-pwd:2/1muCWoOi3J5Wfu+86J7g==
a=ice-options:trickle
a=fingerprint:sha-256 00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00
a=setup:actpass
a=mid:0
a=recvonly
a=rtcp-mux
a=rtcp-rsize
a=rtpmap:96 H264/90000
a=fmtp:96 level-asymmetry-allowed=1;packetization-mode=1;profile-level-id=42e01f
m=audio 9 UDP/TLS/RTP/SAVPF 111
c=IN IP4 0.0.0.0
a=rtcp:9 IN IP4 0.0.0.0
a=ice-ufrag:4ZcD
a=ice-pwd:2/1muCWoOi3J5Wfu+86J7g==
a=ice-options:trickle
a=fingerprint:sha-256 00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00
a=setup:actpass
a=mid:1
a=recvonly
a=rtcp-mux
a=rtpmap:111 opus/48000/2
a=fmtp:111 minptime=10;useinbandfec=1
"""


def main() -> int:
    peer_id = sys.argv[1] if len(sys.argv) > 1 else "test-peer"
    body = json.dumps({"type": "offer", "sdp": OFFER_SDP}).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:8090/webrtc/offer?peer_id={peer_id}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        answer = json.loads(resp.read())

    for line in answer.get("sdp", "").splitlines():
        if line.startswith(("m=video", "a=sendonly", "a=fmtp:", "a=rtpmap:96")):
            print(line)

    for i in range(10):
        time.sleep(1)
        with urllib.request.urlopen("http://127.0.0.1:8090/metrics", timeout=10) as resp:
            metrics = json.loads(resp.read())
        print(
            f"t={i + 1}s video_rtp={metrics.get('webrtc_video_rtp_packets')} "
            f"viewers={metrics.get('viewer_count')}"
        )

    urllib.request.urlopen(
        urllib.request.Request(
            f"http://127.0.0.1:8090/webrtc/disconnect?peer_id={peer_id}",
            method="POST",
        ),
        timeout=10,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
