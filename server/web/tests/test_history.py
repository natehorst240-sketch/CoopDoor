import json
import time

import history
from history import BatteryHistory

T0 = 1_800_000_000


def test_ignores_reports_without_voltage():
    h = BatteryHistory(None)
    assert not h.add({"door_state": "open"}, T0)
    assert not h.add({"voltage": 0}, T0)
    assert h.points == []


def test_records_and_skips_fast_repeats():
    h = BatteryHistory(None)
    assert h.add({"voltage": 4066, "battery": 90, "usb_in_mv": 5000}, T0)
    assert not h.add({"voltage": 4060}, T0 + 5)
    assert h.add({"voltage": 4056}, T0 + 120)
    assert h.points == [{"t": T0, "mv": 4066, "pct": 90, "usb": 5000}, {"t": T0 + 120, "mv": 4056}]


def test_persists_and_prunes(tmp_path):
    f = tmp_path / "b.jsonl"
    now = time.time()
    h = BatteryHistory(f)
    h.add({"voltage": 4000}, now - history.KEEP_S - 60)
    h.add({"voltage": 3990}, now)
    assert [p["mv"] for p in h.points] == [3990]
    h2 = BatteryHistory(f)
    assert [p["mv"] for p in h2.points] == [3990]  # old line dropped on load


def test_retained_replay_not_stored_twice(tmp_path):
    f = tmp_path / "b.jsonl"
    BatteryHistory(f).add({"voltage": 4000, "battery": 80}, T0)
    h = BatteryHistory(f)
    assert not h.add({"voltage": 4000, "battery": 80}, T0 + 3600)  # replay after restart
    assert h.add({"voltage": 4000, "battery": 80}, T0 + 7200)       # a real later report
    assert len(h.points) == 2


def test_file_is_compacted(tmp_path):
    f = tmp_path / "b.jsonl"
    h = BatteryHistory(f)
    for i in range(500):
        h.add({"voltage": 4000 + i}, T0 + i * 60)
    lines = f.read_text().splitlines()
    assert len(lines) <= 2 * len(h.points)
    assert json.loads(lines[-1])["mv"] == 4499


def test_query_window_and_downsample():
    h = BatteryHistory(None)
    for i in range(2000):
        h.add({"voltage": 3500 + i}, T0 + i * 60)
    now = T0 + 1999 * 60
    one_h = h.query(1, now)
    assert all(p["t"] >= now - 3600 for p in one_h) and len(one_h) == 61
    allpts = h.query(48, now)
    assert len(allpts) <= history.MAX_POINTS_OUT + 1
    assert allpts[-1]["mv"] == 3500 + 1999


def test_battery_api(client):
    c, bridge, hub = client
    bridge.inject(hub.on_state({"voltage": 4066, "battery": 90}))
    r = c.get("/api/battery?hours=24").json()
    assert r["hours"] == 24 and r["points"][-1]["mv"] == 4066
    assert c.get("/api/battery?hours=100000").json()["hours"] == history.KEEP_S / 3600


def test_battery_api_needs_login(anon):
    c, _ = anon
    assert c.get("/api/battery").status_code == 401


def test_battery_file_in_data_dir(tmp_path):
    import app as coopweb
    from conftest import FakeBridge, login, make_settings
    from fastapi.testclient import TestClient
    a = coopweb.create_app(make_settings(data_dir=str(tmp_path)), FakeBridge)
    with TestClient(a) as c:
        login(c)
        a.state.bridge.inject(a.state.hub.on_state({"voltage": 3950}))
    assert json.loads((tmp_path / "battery.jsonl").read_text())["mv"] == 3950
