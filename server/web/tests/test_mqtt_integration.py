"""End-to-end against a real mosquitto binary (skipped if not installed)."""
import json
import shutil
import socket
import subprocess
import time

import paho.mqtt.client as mqtt
import pytest
from fastapi.testclient import TestClient

import app as coopweb
from conftest import login, make_settings

pytestmark = pytest.mark.skipif(shutil.which("mosquitto") is None, reason="mosquitto not installed")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def broker(tmp_path):
    port = free_port()
    conf = tmp_path / "m.conf"
    conf.write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\n")
    proc = subprocess.Popen(["mosquitto", "-c", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
            break
        except OSError:
            time.sleep(0.1)
    yield port
    proc.terminate()
    proc.wait(timeout=5)


def wait_for(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def test_end_to_end(broker):
    received = []
    peer = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    peer.on_message = lambda c, u, m: received.append((m.topic, json.loads(m.payload)))
    peer.connect("127.0.0.1", broker)
    peer.subscribe("zigbee2mqtt/coop_door/set", qos=1)
    peer.loop_start()
    # Retained state as Zigbee2MQTT would leave it.
    peer.publish("zigbee2mqtt/coop_door", json.dumps({"door_state": "closed", "position": 0}), retain=True).wait_for_publish()

    try:
        with TestClient(coopweb.create_app(make_settings(mqtt_host="127.0.0.1", mqtt_port=broker))) as c:
            assert login(c).status_code == 303
            assert wait_for(lambda: c.get("/api/status").json()["state"].get("door_state") == "closed")
            assert c.get("/api/status").json()["mqtt_connected"] is True

            assert c.post("/api/door/open").status_code == 200
            assert wait_for(lambda: received == [("zigbee2mqtt/coop_door/set", {"state": "OPEN"})])

            peer.publish("zigbee2mqtt/coop_door/availability", '{"state":"offline"}').wait_for_publish()
            assert wait_for(lambda: c.get("/api/status").json()["availability"] == "offline")
    finally:
        peer.loop_stop()
        peer.disconnect()
