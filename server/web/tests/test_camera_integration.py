"""Camera proxy against a real go2rtc binary with an ffmpeg test pattern.

Skipped unless GO2RTC_BIN points to a go2rtc executable and ffmpeg is installed.
Checks that video flows through the proxy, that the server cuts the stream at
the time limit, that the expired ticket cannot reconnect, and that go2rtc then
releases the source (which is what lets a real camera sleep).
"""
import json
import os
import shutil
import socket
import subprocess
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import app as coopweb
from conftest import FakeBridge, login, make_settings

GO2RTC = os.environ.get("GO2RTC_BIN", "")
pytestmark = pytest.mark.skipif(not (GO2RTC and os.path.exists(GO2RTC) and shutil.which("ffmpeg")),
                                reason="needs GO2RTC_BIN and ffmpeg")
LIMIT = 5


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def go2rtc(tmp_path):
    port, rtsp_port = free_port(), free_port()
    (tmp_path / "go2rtc.yaml").write_text(f"""
streams:
  coop_cam: exec:ffmpeg -hide_banner -loglevel error -re -f lavfi -i testsrc=size=320x180:rate=10 -c:v libx264 -preset ultrafast -tune zerolatency -g 10 -f rtsp {{output}}
api:
  listen: "127.0.0.1:{port}"
rtsp:
  listen: "127.0.0.1:{rtsp_port}"  # the exec: test source publishes through go2rtc's RTSP server
webrtc:
  listen: ""
""")
    proc = subprocess.Popen([GO2RTC, "-config", str(tmp_path / "go2rtc.yaml")],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            httpx.get(url + "/api", timeout=0.2)
            break
        except httpx.HTTPError:
            time.sleep(0.1)
    yield url
    proc.terminate()
    proc.wait(timeout=5)


def stream_info(url):
    return httpx.get(url + "/api/streams").json().get("coop_cam") or {}


def test_stream_is_time_limited_and_source_released(go2rtc):
    a = coopweb.create_app(make_settings(go2rtc_url=go2rtc, camera_seconds=LIMIT), FakeBridge)
    with TestClient(a) as c:
        login(c)
        assert "VideoRTC" in c.get("/cam/video-stream.js").text or c.get("/cam/video-rtc.js").status_code == 200
        ticket = c.post("/api/camera/start").json()["ticket"]
        t0 = time.time()
        binary = 0
        with c.websocket_connect(f"/cam/api/ws?src=coop_cam&ticket={ticket}") as ws:
            ws.send_text(json.dumps({"type": "mse", "value": "avc1.640029,avc1.64002A,avc1.640033,avc1.42E01E"}))
            first = json.loads(ws.receive_text())
            assert first["type"] == "mse" and "avc1" in first["value"], first
            while True:
                try:
                    msg = ws.receive()
                except WebSocketDisconnect:
                    break
                if msg["type"] == "websocket.close":
                    break
                if msg.get("bytes"):
                    binary += len(msg["bytes"])
                    if binary and stream_info(go2rtc).get("consumers") is None:
                        pytest.fail("go2rtc reports no consumer while streaming")
        elapsed = time.time() - t0
        assert binary > 10_000, "no video data came through the proxy"
        assert LIMIT - 0.5 <= elapsed <= LIMIT + 3, f"stream ended after {elapsed:.1f}s"

        # The expired ticket cannot reconnect (the player's auto-reconnect is refused).
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(f"/cam/api/ws?src=coop_cam&ticket={ticket}") as ws:
                ws.receive_text()

    # go2rtc drops the consumer and then stops pulling from the source.
    deadline = time.time() + 15
    info = stream_info(go2rtc)
    while time.time() < deadline:
        info = stream_info(go2rtc)
        producers_active = any(p.get("id") or p.get("receivers") for p in (info.get("producers") or []))
        if not info.get("consumers") and not producers_active:
            break
        time.sleep(0.5)
    assert not info.get("consumers"), info
    assert not any(p.get("id") or p.get("receivers") for p in (info.get("producers") or [])), info
