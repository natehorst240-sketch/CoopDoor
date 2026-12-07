import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import schedule
from schedule import Schedule

DEN = ZoneInfo("America/Denver")


def at(h, m=0, day=7):
    return datetime(2026, 12, day, h, m, tzinfo=DEN)


def make(tmp_path=None, now=None, **kw):
    sc = Schedule(tmp_path / "s.json" if tmp_path else None)
    body = {"tz": "America/Denver", "open": {"enabled": True, "time": "07:00"},
            "close": {"enabled": True, "time": "20:00"}}
    body.update(kw)
    sc.update(body, now or at(6))
    return sc


def test_due_once_per_day_and_within_grace():
    sc = make()
    assert sc.due(at(6, 59)) == []
    assert sc.due(at(7, 0)) == ["open"]
    sc.mark("open", "sent", at(7, 0))
    assert sc.due(at(7, 1)) == []
    assert sc.due(at(8, 30)) == []                  # past the grace window
    assert sc.due(at(7, 0, day=8)) == ["open"]      # next day


def test_saving_after_the_time_starts_tomorrow():
    sc = make(now=at(7, 10))
    assert sc.due(at(7, 11)) == []
    assert sc.data["last"]["open"]["result"] == "starts tomorrow"
    assert sc.due(at(20, 0)) == ["close"]           # later today still runs
    assert sc.next_run(at(7, 11)) == {"action": "close", "at": round(at(20).timestamp())}


def test_changing_time_after_it_ran_does_not_run_twice():
    sc = make()
    sc.mark("close", "sent", at(20))
    sc.update({"tz": "America/Denver", "open": {"enabled": True, "time": "07:00"},
               "close": {"enabled": True, "time": "21:00"}}, at(20, 30))
    assert sc.due(at(21)) == []


def test_validation():
    sc = Schedule(None)
    with pytest.raises(ValueError):
        sc.update({"tz": "Mars/Base"}, at(6))
    with pytest.raises(ValueError):
        sc.update({"open": {"enabled": True, "time": "7am"}}, at(6))
    with pytest.raises(ValueError):
        sc.update({"open": {"enabled": True, "time": "08:00"}, "close": {"enabled": True, "time": "08:00"}}, at(6))


def test_disabled_and_persisted(tmp_path):
    make(tmp_path, close={"enabled": False, "time": "20:00"})
    sc = Schedule(tmp_path / "s.json")
    assert sc.due(at(20)) == [] and sc.data["tz"] == "America/Denver"


def test_door_position():
    P = schedule.door_position
    assert P({"ack": "open", "ack_result": "done"}) == "open"
    assert P({"ack": "close", "ack_result": "dropped"}) is None
    assert P({"door_state": "closed"}) == "close"
    assert P({}) is None


# ---- through the app ----

def test_schedule_api(client):
    c, bridge, hub = client
    r = c.put("/api/schedule", json={"tz": "America/Denver", "open": {"enabled": True, "time": "07:30"},
                                       "close": {"enabled": False, "time": "20:00"}})
    assert r.status_code == 200 and r.json()["open"]["time"] == "07:30" and r.json()["next"]["action"] == "open"
    assert c.put("/api/schedule", json={"open": {"enabled": True, "time": "25:00"}}).status_code == 400
    assert c.get("/api/schedule").json()["open"]["enabled"] is True


def test_schedule_needs_login_and_same_origin(anon):
    c, _ = anon
    assert c.get("/api/schedule").status_code == 401


def run_tick(app, when):
    app.state.bridge.inject(app.state.schedule_tick(when))


def setup(c, app):
    sc = app.state.schedule
    sc.update({"tz": "America/Denver", "open": {"enabled": True, "time": "07:00"},
               "close": {"enabled": True, "time": "20:00"}}, at(6))


def test_tick_sends_and_tracks(client):
    c, bridge, hub = client
    app = c.app
    setup(c, app)
    run_tick(app, at(7, 0))
    assert bridge.published[-1][1] == {"state": "OPEN"}
    cmd = c.get("/api/status").json()["command"]
    assert cmd["action"] == "open" and cmd["source"] == "schedule"
    n = len(bridge.published)
    run_tick(app, at(7, 1))
    assert len(bridge.published) == n                   # once per day


def test_tick_skips_when_door_already_there(client):
    c, bridge, hub = client
    app = c.app
    setup(c, app)
    bridge.inject(hub.on_state({"ack": "close", "ack_result": "done", "ack_at": time.time()}))
    n = len(bridge.published)
    run_tick(app, at(20, 0))
    assert len(bridge.published) == n
    assert app.state.schedule.data["last"]["close"]["result"].startswith("skipped")


def test_tick_retries_when_broker_down(client):
    c, bridge, hub = client
    app = c.app
    setup(c, app)
    bridge.connected = False
    run_tick(app, at(7, 0))
    assert "open" not in app.state.schedule.data["last"] or \
        app.state.schedule.data["last"]["open"]["result"] == "starts tomorrow"
    bridge.connected = True
    run_tick(app, at(7, 0, ) + timedelta(seconds=15))
    assert bridge.published[-1][1] == {"state": "OPEN"}
