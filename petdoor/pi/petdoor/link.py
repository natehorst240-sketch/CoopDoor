"""MQTT to the home server's broker.

<base>/state         retained JSON, the door's whole status (on change and every 30 s)
<base>/availability  retained "online" / "offline" (last will)
<base>/event         one JSON per event (dog visit, paw press, mode change...)
<base>/event/<id>/jpg  the event's snapshot, JPEG bytes
<base>/ack           reply to each dashboard command that carried an "id"
<base>/set           dashboard commands (JSON), see Brain.command()
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Callable

log = logging.getLogger("petdoor.link")


class MqttLink:
    def __init__(self, cfg: dict, on_command: Callable[[dict], None], on_connected: Callable[[], None]) -> None:
        import paho.mqtt.client as mqtt

        self.base = cfg["base"].rstrip("/")
        self.on_command, self.on_connected = on_command, on_connected
        self.connected = threading.Event()
        # Clean session: a door command sent while the Pi was offline must not run hours later.
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="petdoor-pi", clean_session=True)
        if cfg.get("user"):
            c.username_pw_set(cfg["user"], cfg.get("password") or None)
        c.will_set(f"{self.base}/availability", "offline", qos=1, retain=True)
        c.on_connect, c.on_disconnect, c.on_message = self._on_connect, self._on_disconnect, self._on_message
        c.reconnect_delay_set(1, 30)
        c.connect_async(cfg["host"], int(cfg["port"]), keepalive=30)
        self.client = c

    def start(self) -> None:
        self.client.loop_start()

    def stop(self) -> None:
        if self.connected.is_set():
            self.client.publish(f"{self.base}/availability", "offline", qos=1, retain=True).wait_for_publish(2)
        self.client.loop_stop()
        self.client.disconnect()

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            log.warning("MQTT connect failed: %s", reason_code)
            return
        self.connected.set()
        client.subscribe(f"{self.base}/set", qos=1)
        client.publish(f"{self.base}/availability", "online", qos=1, retain=True)
        log.info("MQTT connected")
        self.on_connected()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        self.connected.clear()
        log.warning("MQTT disconnected: %s", reason_code)

    def _on_message(self, client, userdata, msg) -> None:
        try:
            payload = json.loads(msg.payload)
        except ValueError:
            log.warning("non-JSON command ignored")
            return
        if isinstance(payload, dict):
            self.on_command(payload)

    def publish_json(self, sub: str, obj: dict, retain: bool = False) -> None:
        self.client.publish(f"{self.base}/{sub}", json.dumps(obj), qos=1, retain=retain)

    def publish_bytes(self, sub: str, data: bytes) -> None:
        self.client.publish(f"{self.base}/{sub}", data, qos=1)
