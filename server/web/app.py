"""Coop door dashboard: camera iframe (go2rtc), door commands and live status.

Commands are published to zigbee2mqtt/<device>/set; status comes from the
retained/live zigbee2mqtt/<device> topic and is pushed to browsers over a
WebSocket (GET /api/status is a polling fallback).

No authentication: LAN use only. Do not port-forward this.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

log = logging.getLogger("coopweb")

MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USER = os.environ.get("MQTT_USER") or None
MQTT_PASSWORD = os.environ.get("MQTT_PASSWORD") or None
Z2M_BASE = os.environ.get("Z2M_BASE_TOPIC", "zigbee2mqtt")
DEVICE = os.environ.get("DEVICE_NAME", "coop_door")
# Empty = the page builds http://<page host>:1984/stream.html?src=coop_cam&mode=webrtc,mse
STREAM_URL = os.environ.get("STREAM_URL", "")
STREAM_SRC = os.environ.get("STREAM_SRC", "coop_cam")

STATIC_DIR = Path(__file__).parent / "static"

# action -> payload for zigbee2mqtt/<device>/set (see zigbee2mqtt/external_converters/coop_door.mjs)
COMMANDS: dict[str, dict[str, str]] = {
    "open": {"state": "OPEN"},
    "close": {"state": "CLOSE"},
    "stop": {"state": "STOP"},
    "ack": {"service": "acknowledge"},
    "ref_closed": {"service": "reference_closed"},
    "ref_open": {"service": "reference_open"},
}
# Setting a position reference tells the controller where the door is without
# any sensor confirming it; require an explicit confirmation flag.
NEEDS_CONFIRM = {"ref_closed", "ref_open"}


class StatusHub:
    """Latest device state plus WebSocket fan-out. All methods run on the event loop."""

    def __init__(self) -> None:
        self.state: dict[str, Any] = {}
        self.availability: Optional[str] = None
        self.updated: Optional[float] = None
        self.mqtt_connected = False
        self._clients: set[WebSocket] = set()

    def snapshot(self) -> dict[str, Any]:
        return {
            "device": DEVICE,
            "state": self.state,
            "availability": self.availability,
            "updated": self.updated,
            "mqtt_connected": self.mqtt_connected,
        }

    async def broadcast(self) -> None:
        msg = json.dumps(self.snapshot())
        dead = []
        for ws in self._clients:
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)

    async def on_state(self, payload: dict[str, Any]) -> None:
        self.state.update(payload)
        self.updated = time.time()
        await self.broadcast()

    async def on_availability(self, value: str) -> None:
        self.availability = value
        await self.broadcast()

    async def on_connection(self, connected: bool) -> None:
        self.mqtt_connected = connected
        await self.broadcast()

    def add(self, ws: WebSocket) -> None:
        self._clients.add(ws)

    def remove(self, ws: WebSocket) -> None:
        self._clients.discard(ws)


def parse_availability(raw: bytes) -> str:
    """Z2M publishes {"state":"online"} (2.x) or plain "online" (legacy)."""
    text = raw.decode("utf-8", "replace").strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and "state" in obj:
            return str(obj["state"])
        if isinstance(obj, str):
            return obj
    except ValueError:
        pass
    return text


class MqttBridge:
    """paho-mqtt client on its own thread, forwarding into the asyncio loop."""

    def __init__(self, hub: StatusHub) -> None:
        self.hub = hub
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.client = None
        self._connected = threading.Event()

    @property
    def state_topic(self) -> str:
        return f"{Z2M_BASE}/{DEVICE}"

    def _post(self, coro_fn: Callable, *args) -> None:
        if self.loop:
            asyncio.run_coroutine_threadsafe(coro_fn(*args), self.loop)

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        import paho.mqtt.client as mqtt

        self.loop = loop
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"coopweb-{os.getpid()}")
        if MQTT_USER:
            c.username_pw_set(MQTT_USER, MQTT_PASSWORD)
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        c.reconnect_delay_set(1, 30)
        c.connect_async(MQTT_HOST, MQTT_PORT, keepalive=30)
        c.loop_start()
        self.client = c

    def stop(self) -> None:
        if self.client:
            self.client.loop_stop()
            self.client.disconnect()

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            log.warning("MQTT connect failed: %s", reason_code)
            return
        self._connected.set()
        client.subscribe([(self.state_topic, 0), (f"{self.state_topic}/availability", 0)])
        self._post(self.hub.on_connection, True)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        self._connected.clear()
        self._post(self.hub.on_connection, False)

    def _on_message(self, client, userdata, msg) -> None:
        if msg.topic == self.state_topic:
            try:
                payload = json.loads(msg.payload)
            except ValueError:
                log.warning("non-JSON state payload ignored")
                return
            if isinstance(payload, dict):
                self._post(self.hub.on_state, payload)
        elif msg.topic == f"{self.state_topic}/availability":
            self._post(self.hub.on_availability, parse_availability(msg.payload))

    def publish(self, topic: str, payload: dict[str, Any]) -> bool:
        if not self.client or not self._connected.is_set():
            return False
        info = self.client.publish(topic, json.dumps(payload), qos=1)
        return info.rc == 0


def create_app(bridge_factory: Optional[Callable[[StatusHub], Any]] = None) -> FastAPI:
    hub = StatusHub()
    bridge = (bridge_factory or MqttBridge)(hub)

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        bridge.start(asyncio.get_running_loop())
        try:
            yield
        finally:
            bridge.stop()

    app = FastAPI(title="Coop door", lifespan=lifespan)
    app.state.hub = hub
    app.state.bridge = bridge

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/config")
    async def config() -> dict[str, str]:
        return {"stream_url": STREAM_URL, "stream_src": STREAM_SRC, "device": DEVICE}

    @app.get("/api/status")
    async def status() -> dict[str, Any]:
        return hub.snapshot()

    @app.post("/api/door/{action}")
    async def door(action: str, confirm: bool = False) -> dict[str, Any]:
        payload = COMMANDS.get(action)
        if payload is None:
            raise HTTPException(404, f"unknown action {action!r}")
        if action in NEEDS_CONFIRM and not confirm:
            raise HTTPException(400, "position reference requires confirm=true after checking the door visually")
        topic = f"{Z2M_BASE}/{DEVICE}/set"
        if not bridge.publish(topic, payload):
            raise HTTPException(503, "MQTT broker not connected")
        return {"published": payload, "topic": topic}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        await websocket.accept()
        hub.add(websocket)
        try:
            await websocket.send_text(json.dumps(hub.snapshot()))
            while True:
                await websocket.receive_text()  # keep-alive; client messages ignored
        except WebSocketDisconnect:
            pass
        finally:
            hub.remove(websocket)

    return app


app = create_app()  # MQTT connects only when the server starts (lifespan)
