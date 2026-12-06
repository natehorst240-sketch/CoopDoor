import asyncio

import pytest
from fastapi.testclient import TestClient

import app as coopweb


class FakeBridge:
    def __init__(self, hub):
        self.hub = hub
        self.published = []
        self.connected = True
        self.loop = None

    def start(self, loop):
        self.loop = loop

    def stop(self):
        pass

    def publish(self, topic, payload):
        if not self.connected:
            return False
        self.published.append((topic, payload))
        return True

    def inject(self, coro):
        asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=2)


@pytest.fixture
def client():
    a = coopweb.create_app(FakeBridge)
    with TestClient(a) as c:
        yield c, a.state.bridge, a.state.hub


@pytest.mark.parametrize(
    "action,payload",
    [
        ("open", {"state": "OPEN"}),
        ("close", {"state": "CLOSE"}),
        ("stop", {"state": "STOP"}),
        ("ack", {"service": "acknowledge"}),
    ],
)
def test_commands_publish_to_set_topic(client, action, payload):
    c, bridge, _ = client
    r = c.post(f"/api/door/{action}")
    assert r.status_code == 200
    assert bridge.published == [("zigbee2mqtt/coop_door/set", payload)]


def test_reference_requires_confirmation(client):
    c, bridge, _ = client
    assert c.post("/api/door/ref_closed").status_code == 400
    assert bridge.published == []
    r = c.post("/api/door/ref_closed?confirm=true")
    assert r.status_code == 200
    assert bridge.published == [("zigbee2mqtt/coop_door/set", {"service": "reference_closed"})]


def test_unknown_action(client):
    c, bridge, _ = client
    assert c.post("/api/door/explode").status_code == 404
    assert bridge.published == []


def test_broker_down_returns_503(client):
    c, bridge, _ = client
    bridge.connected = False
    assert c.post("/api/door/open").status_code == 503


def test_status_and_websocket_push(client):
    c, bridge, hub = client
    with c.websocket_connect("/ws") as ws:
        first = ws.receive_json()
        assert first["state"] == {}
        bridge.inject(hub.on_state({"door_state": "closed", "position": 0}))
        pushed = ws.receive_json()
        assert pushed["state"]["door_state"] == "closed"
        bridge.inject(hub.on_state({"obstruction": True}))
        pushed = ws.receive_json()
        assert pushed["state"] == {"door_state": "closed", "position": 0, "obstruction": True}
        bridge.inject(hub.on_availability("offline"))
        assert ws.receive_json()["availability"] == "offline"
    s = c.get("/api/status").json()
    assert s["state"]["obstruction"] is True and s["availability"] == "offline"


def test_index_and_config(client):
    c, _, _ = client
    r = c.get("/")
    assert r.status_code == 200 and "stream.html" in r.text
    cfg = c.get("/api/config").json()
    assert cfg["stream_src"] == "coop_cam" and cfg["device"] == "coop_door"


@pytest.mark.parametrize(
    "raw,expected",
    [(b'{"state":"online"}', "online"), (b"offline", "offline"), (b'"online"', "online")],
)
def test_parse_availability(raw, expected):
    assert coopweb.parse_availability(raw) == expected
