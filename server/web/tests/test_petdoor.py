import json
import threading

import pytest
from fastapi.testclient import TestClient

import app as coopweb
import petdoor
from conftest import FakeBridge, login, make_settings

JPG = b"\xff\xd8\xff\xe0" + b"0" * 100


@pytest.fixture
def pet(tmp_path):
    a = coopweb.create_app(make_settings(data_dir=str(tmp_path)), FakeBridge)
    with TestClient(a) as c:
        assert login(c).status_code == 303
        yield c, a.state.bridge, a.state.hub, tmp_path


def deliver(bridge, hub, topic, payload):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    handler = petdoor.route(hub.pet, topic, raw)
    assert handler, topic
    bridge.inject(handler())


def test_state_and_events_reach_the_page(pet):
    c, bridge, hub, tmp = pet
    with c.websocket_connect("/ws") as ws:
        assert ws.receive_json()["pet"]["state"] == {}
        deliver(bridge, hub, "petdoor/state", {"mode": "auto", "door": "closed"})
        assert ws.receive_json()["pet"]["state"]["door"] == "closed"
        deliver(bridge, hub, "petdoor/availability", b"online")
        assert ws.receive_json()["pet"]["availability"] == "online"
    deliver(bridge, hub, "petdoor/event", {"id": "e1", "t": 1, "kind": "dog", "labelable": True, "image": True})
    deliver(bridge, hub, "petdoor/event/e1/jpg", JPG)
    deliver(bridge, hub, "petdoor/event", {"id": "e2", "t": 2, "kind": "paw"})
    evs = c.get("/api/pet/events").json()["events"]
    assert [e["id"] for e in evs] == ["e2", "e1"] and evs[1]["has_image"] and not evs[0]["has_image"]
    assert c.get("/api/pet/events?kind=dog").json()["events"][0]["id"] == "e1"
    r = c.get("/api/pet/image/e1")
    assert r.status_code == 200 and r.content == JPG
    assert c.get("/api/pet/image/e2").status_code == 404
    assert c.get("/api/pet/image/..%2Fx").status_code == 404
    # survives a restart
    a2 = coopweb.create_app(make_settings(data_dir=str(tmp)), FakeBridge)
    with TestClient(a2) as c2:
        login(c2)
        assert [e["id"] for e in c2.get("/api/pet/events").json()["events"]] == ["e2", "e1"]


def test_bad_messages_ignored(pet):
    c, bridge, hub, _ = pet
    assert petdoor.route(hub.pet, "petdoor/state", b"not json") is None
    assert petdoor.route(hub.pet, "other/state", b"{}") is None
    deliver(bridge, hub, "petdoor/event", {"id": "../../x", "kind": "dog"})
    deliver(bridge, hub, "petdoor/event/e9/jpg", b"not a jpeg")
    assert c.get("/api/pet/events").json()["events"] == []


def answer_next(bridge, hub, ok=True, detail="fine"):
    """Reply to the next command the page sends, like the Pi does."""
    before = sum(1 for t, _ in bridge.published if t == "petdoor/set")

    def run():
        import time
        for _ in range(200):
            sets = [p for t, p in bridge.published if t == "petdoor/set"]
            if len(sets) > before:
                bridge.inject(hub.pet.on_ack({"id": sets[-1]["id"], "ok": ok, "detail": detail}))
                return
            time.sleep(0.01)
    threading.Thread(target=run, daemon=True).start()


def test_command_waits_for_the_pi(pet):
    c, bridge, hub, _ = pet
    answer_next(bridge, hub)
    r = c.post("/api/pet/command", json={"mode": "locked"})
    assert r.json() == {"ok": True, "detail": "fine"}
    topic, payload = bridge.published[-1]
    assert topic == "petdoor/set" and payload["mode"] == "locked" and payload["id"] and payload["at"]


def test_label_is_remembered(pet):
    c, bridge, hub, _ = pet
    deliver(bridge, hub, "petdoor/event", {"id": "e1", "kind": "dog", "labelable": True})
    answer_next(bridge, hub)
    assert c.post("/api/pet/command", json={"label": {"event": "e1", "as": "him"}}).json()["ok"]
    assert c.get("/api/pet/events").json()["events"][0]["label"] == "him"
    answer_next(bridge, hub, ok=False, detail="no crops kept")
    r = c.post("/api/pet/command", json={"label": {"event": "e1", "as": "not_him"}}).json()
    assert r == {"ok": False, "detail": "no crops kept"}
    assert c.get("/api/pet/events").json()["events"][0]["label"] == "him"


@pytest.mark.parametrize("body", [
    {"mode": "party"}, {"door": "explode"}, {"paw": {"outside": "yes"}}, {"label": {"event": "../x", "as": "him"}},
    {"label": {"event": "e1", "as": "cat"}}, {"settings": {"threshold": 5}}, {"settings": {"evil": 1}},
    {"forget_training": False}, {"ir": "disco"}, {"mode": "auto", "door": "open"}, {"shell": "rm"}, [1]])
def test_command_validation(pet, body):
    c, bridge, _, _ = pet
    assert c.post("/api/pet/command", json=body).status_code == 400
    assert bridge.published == []


def test_no_answer_and_broker_down(pet, monkeypatch):
    c, bridge, hub, _ = pet
    orig = hub.pet.command

    async def quick(cmd, publish, wait_s=6.0):
        return await orig(cmd, publish, 0.05)
    monkeypatch.setattr(hub.pet, "command", quick)
    assert c.post("/api/pet/command", json={"door": "open"}).json() == {
        "ok": False, "detail": "no answer from the dog door (offline?)"}
    bridge.connected = False
    assert c.post("/api/pet/command", json={"door": "open"}).json()["detail"] == "MQTT broker not connected"


def test_requires_login_and_can_be_disabled(anon, tmp_path):
    c, _ = anon
    assert c.get("/api/pet/events").status_code == 401
    assert c.post("/api/pet/command", json={"mode": "auto"}).status_code in (401, 403)
    a = coopweb.create_app(make_settings(pet_base=""), FakeBridge)
    with TestClient(a) as c2:
        login(c2)
        assert c2.get("/api/pet/events").status_code == 404
        assert c2.get("/api/status").json()["pet"] is None
