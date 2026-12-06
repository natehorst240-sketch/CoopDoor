import time

import app as coopweb
from conftest import FakeBridge, login, make_settings
from fastapi.testclient import TestClient

R = coopweb.command_result
NOW = 1_800_000_000


def test_interim_button_ack():
    assert R("open", NOW, {"ack": "open", "ack_result": "done", "ack_at": NOW + 300})[0] == "ok"
    assert R("open", NOW, {"ack": "open", "ack_result": "dropped", "ack_at": NOW + 300})[0] == "failed"
    assert R("stop", NOW, {"ack": "stop", "ack_result": "ignored", "ack_at": NOW + 5})[0] == "failed"
    assert R("open", NOW, {"ack": "open", "ack_result": "done", "ack_at": 0})[0] == "ok"  # clock not set yet
    # an old retained ack (from before this command) does not count
    assert R("open", NOW, {"ack": "open", "ack_result": "done", "ack_at": NOW - 3600}) is None
    # an ack for a different command does not count
    assert R("close", NOW, {"ack": "open", "ack_result": "done", "ack_at": NOW + 5}) is None
    # a check-in without any ack keeps waiting
    assert R("open", NOW, {"door_state": "pressed OK (close) 06:00", "voltage": 3900}) is None


def test_revd_door_state():
    assert R("open", NOW, {"door_state": "opening"})[0] == "ok"
    assert R("close", NOW, {"door_state": "closed"})[0] == "ok"
    assert R("close", NOW, {"door_state": "open"}) is None
    assert R("close", NOW, {"door_state": "obstruction"})[0] == "failed"


def test_command_lifecycle(client):
    c, bridge, hub = client
    c.post("/api/door/open")
    cmd = c.get("/api/status").json()["command"]
    assert cmd["action"] == "open" and cmd["status"] == "pending"
    bridge.inject(hub.on_state({"voltage": 3900}))                   # unrelated check-in
    assert c.get("/api/status").json()["command"]["status"] == "pending"
    bridge.inject(hub.on_state({"ack": "open", "ack_result": "done", "ack_at": time.time()}))
    cmd = c.get("/api/status").json()["command"]
    assert cmd["status"] == "ok" and cmd["done_at"]
    c.post("/api/door/ack")                                          # service commands are not tracked
    assert c.get("/api/status").json()["command"]["action"] == "open"


def test_command_times_out():
    a = coopweb.create_app(make_settings(command_timeout_s=1), FakeBridge)
    with TestClient(a) as c:
        login(c)
        c.post("/api/door/close")
        time.sleep(1.5)
        cmd = c.get("/api/status").json()["command"]
        assert cmd["status"] == "timeout"


def test_update_mode_tracked(client):
    c, bridge, hub = client
    c.post("/api/door/update_mode")
    assert bridge.published[-1][1] == {"maintenance": "ota"}
    assert c.get("/api/status").json()["command"]["status"] == "pending"
    bridge.inject(hub.on_state({"ack": "update_mode", "ack_result": "ready", "ack_at": time.time()}))
    assert c.get("/api/status").json()["command"]["status"] == "ok"
