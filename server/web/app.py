"""Coop door dashboard: password login, door commands, live status, and a
time-limited camera view (go2rtc, proxied). Installable as a PWA.

Status comes from zigbee2mqtt/<device>; commands go to zigbee2mqtt/<device>/set.
Status is pushed to the browser over /ws, with GET /api/status as a polling fallback.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

import auth
import history
import schedule
import camera
import icons
import petdoor

log = logging.getLogger("coopweb")
STATIC_DIR = Path(__file__).parent / "static"


@dataclass
class Settings:
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_user: Optional[str] = None
    mqtt_password: Optional[str] = None
    z2m_base: str = "zigbee2mqtt"
    device: str = "coop_door"
    go2rtc_url: str = "http://go2rtc:1984"
    stream_src: str = "coop_cam"
    camera_seconds: int = 60
    command_timeout_s: int = 1500
    data_dir: str = "/app/data"
    password_hash: str = ""
    session_secret: str = ""
    session_days: int = 30
    cookie_secure: str = "auto"  # auto | true | false
    custom_icon: str = "/app/custom-icon/icon.png"
    pet_base: str = "petdoor"  # dog door (Raspberry Pi) MQTT topic prefix; "" = no dog door

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        return cls(
            mqtt_host=e("MQTT_HOST", "localhost"),
            mqtt_port=int(e("MQTT_PORT", "1883")),
            mqtt_user=e("MQTT_USER") or None,
            mqtt_password=e("MQTT_PASSWORD") or None,
            z2m_base=e("Z2M_BASE_TOPIC", "zigbee2mqtt"),
            device=e("DEVICE_NAME", "coop_door"),
            go2rtc_url=e("GO2RTC_URL", "http://go2rtc:1984").rstrip("/"),
            stream_src=e("STREAM_SRC", "coop_cam"),
            camera_seconds=int(e("CAMERA_SECONDS", "60")),
            command_timeout_s=int(e("COMMAND_TIMEOUT_S", "1500")),
            data_dir=e("DATA_DIR", "/app/data"),
            password_hash=e("APP_PASSWORD_HASH", ""),
            session_secret=e("SESSION_SECRET", ""),
            session_days=int(e("SESSION_DAYS", "30")),
            cookie_secure=e("COOKIE_SECURE", "auto").lower(),
            custom_icon=e("CUSTOM_ICON", "/app/custom-icon/icon.png"),
            pet_base=e("PET_TOPIC", "petdoor").strip().rstrip("/"),
        )

    def check(self) -> None:
        if not auth.is_valid_hash(self.password_hash):
            raise SystemExit("APP_PASSWORD_HASH missing or invalid: run `python app.py hash-password`")
        if len(self.session_secret) < 32:
            raise SystemExit("SESSION_SECRET must be at least 32 characters (e.g. `openssl rand -hex 32`)")
        if not 5 <= self.camera_seconds <= 600:
            raise SystemExit("CAMERA_SECONDS must be 5..600")


# action -> payload for zigbee2mqtt/<device>/set (see zigbee2mqtt/external_converters/coop_door.mjs)
COMMANDS: dict[str, dict[str, str]] = {
    "open": {"state": "OPEN"},
    "close": {"state": "CLOSE"},
    "stop": {"state": "STOP"},
    "ack": {"service": "acknowledge"},
    "ref_closed": {"service": "reference_closed"},
    "ref_open": {"service": "reference_open"},
    # Interim XIAO C6 button only: stay awake for a Wi-Fi firmware upload.
    "update_mode": {"maintenance": "ota"},
}
# A position reference tells the controller where the door is with no sensor
# to confirm it, so it needs an explicit confirmation flag.
NEEDS_CONFIRM = {"ref_closed", "ref_open"}

# Reachable without logging in: the login page and what a browser needs to
# install the PWA (manifests are fetched without cookies).
# Theme files (stylesheet, Orbitron font) are public so the login page can use them.
ASSETS = {"synthwave.css": "text/css", "orbitron-700.woff2": "font/woff2", "orbitron-900.woff2": "font/woff2"}
PUBLIC_PATHS = ({"/login", "/manifest.webmanifest", "/sw.js"} | {f"/icons/{n}" for n in icons.VARIANTS}
                | {f"/assets/{n}" for n in ASSETS})


TRACKED = {"open", "close", "stop", "update_mode"}


def command_result(action: str, sent_at: float, msg: dict[str, Any]) -> Optional[tuple[str, str]]:
    """Did this state message confirm (ok) or refuse (failed) the waiting command?
    None = not decided yet. Understands the interim C6 button's explicit ack and
    the Rev D controller's door_state."""
    ack, ack_at = msg.get("ack"), msg.get("ack_at") or 0
    if ack == action and (not ack_at or ack_at >= sent_at - 120):  # ack_at 0: device clock not set
        result = msg.get("ack_result")
        if result == "done":
            return "ok", {"open": "Button pressed to open", "close": "Button pressed to close"}.get(action, "Done")
        if result == "dropped":
            return "failed", "The door dropped the command as stale"
        if result == "ready":
            return "ok", "Ready for a Wi-Fi upload for 10 min (network port coop-door in the Arduino IDE)"
        if result == "ignored":
            return "failed", "This door controller cannot stop a move"
    ds = msg.get("door_state")
    if ds in ("fault", "obstruction"):
        return "failed", f"Door reports {ds}"
    ok_states = {"open": {"opening", "open"}, "close": {"closing", "closed"}, "stop": {"stopped", "open", "closed"}}
    if ds in ok_states.get(action, ()):
        return "ok", f"Door {ds}"
    return None


class StatusHub:
    """Latest device state plus WebSocket fan-out. All methods run on the event loop."""

    def __init__(self, device: str, battery: Optional["history.BatteryHistory"] = None) -> None:
        self.device = device
        self.battery = battery or history.BatteryHistory(None)
        self.state: dict[str, Any] = {}
        self.availability: Optional[str] = None
        self.updated: Optional[float] = None
        self.mqtt_connected = False
        self.command: Optional[dict[str, Any]] = None  # last command sent from the page and its outcome
        self.pet: Optional["petdoor.PetDoor"] = None   # dog door, if configured
        self._clients: set[WebSocket] = set()

    def snapshot(self) -> dict[str, Any]:
        return {"device": self.device, "state": self.state, "availability": self.availability,
                "updated": self.updated, "mqtt_connected": self.mqtt_connected, "command": self.command,
                "pet": self.pet.view() if self.pet else None}

    async def broadcast(self) -> None:
        msg = json.dumps(self.snapshot())
        for ws in list(self._clients):
            try:
                await ws.send_text(msg)
            except Exception:
                self._clients.discard(ws)

    async def on_state(self, payload: dict[str, Any]) -> None:
        self.state.update(payload)
        self.updated = time.time()
        self.battery.add(payload, self.updated)
        c = self.command
        if c and c["status"] == "pending":
            outcome = command_result(c["action"], c["sent_at"], payload)
            if outcome:
                c.update(status=outcome[0], detail=outcome[1], done_at=self.updated)
        await self.broadcast()

    async def command_sent(self, action: str, timeout_s: float, source: str = "page") -> None:
        """Track a command until the door confirms it, refuses it, or stays silent."""
        if action not in TRACKED:
            return
        c = {"action": action, "sent_at": time.time(), "status": "pending", "detail": "", "done_at": None,
             "timeout_s": timeout_s, "source": source}
        self.command = c
        await self.broadcast()

        async def expire() -> None:
            await asyncio.sleep(timeout_s)
            if self.command is c and c["status"] == "pending":
                c.update(status="timeout", detail=f"No response from the door in {round(timeout_s / 60)} min",
                         done_at=time.time())
                await self.broadcast()

        asyncio.get_running_loop().create_task(expire())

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

    def __init__(self, hub: StatusHub, settings: Settings) -> None:
        self.hub = hub
        self.s = settings
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.client = None
        self._connected = threading.Event()

    @property
    def state_topic(self) -> str:
        return f"{self.s.z2m_base}/{self.s.device}"

    def _post(self, coro_fn: Callable, *args) -> None:
        if self.loop:
            asyncio.run_coroutine_threadsafe(coro_fn(*args), self.loop)

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        import paho.mqtt.client as mqtt

        self.loop = loop
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"coopweb-{os.getpid()}")
        if self.s.mqtt_user:
            c.username_pw_set(self.s.mqtt_user, self.s.mqtt_password)
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        c.reconnect_delay_set(1, 30)
        c.connect_async(self.s.mqtt_host, self.s.mqtt_port, keepalive=30)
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
        subs = [(self.state_topic, 0), (f"{self.state_topic}/availability", 0)]
        if self.hub.pet:
            subs += [(t, 1) for t in petdoor.topics(self.hub.pet.base)]
        client.subscribe(subs)
        self._post(self.hub.on_connection, True)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        self._connected.clear()
        self._post(self.hub.on_connection, False)

    def _on_message(self, client, userdata, msg) -> None:
        if self.hub.pet:
            handler = petdoor.route(self.hub.pet, msg.topic, msg.payload)
            if handler:
                if self.loop:
                    asyncio.run_coroutine_threadsafe(handler(), self.loop)
                return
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
        return self.client.publish(topic, json.dumps(payload), qos=1).rc == 0


def client_key(request_or_ws) -> str:
    # Behind a tunnel every request arrives from the tunnel process. Tailscale
    # Serve/Funnel sets X-Forwarded-For (overwriting any client value);
    # Cloudflare sets CF-Connecting-IP. Direct LAN clients could fake these,
    # which only affects their own lockout bucket.
    h = request_or_ws.headers
    fwd = (h.get("x-forwarded-for") or "").split(",")[0].strip()
    return h.get("cf-connecting-ip") or fwd or (request_or_ws.client.host if request_or_ws.client else "?")


def create_app(settings: Optional[Settings] = None,
               bridge_factory: Optional[Callable[[StatusHub, Settings], Any]] = None) -> FastAPI:
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    s = settings or Settings.from_env()
    s.check()
    data_dir = Path(s.data_dir)
    hist_path = data_dir / "battery.jsonl" if data_dir.is_dir() else None
    if hist_path is None:
        log.warning("%s missing: battery history is kept in memory only", data_dir)
    hub = StatusHub(s.device, history.BatteryHistory(hist_path))
    if s.pet_base:
        hub.pet = petdoor.PetDoor(s.pet_base, data_dir if hist_path else None, hub.broadcast)
    sched = schedule.Schedule(data_dir / "schedule.json" if hist_path else None)
    bridge = (bridge_factory or MqttBridge)(hub, s)
    sessions = auth.Sessions(s.session_secret, s.password_hash, s.session_days * 86400)
    throttle = auth.LoginThrottle()
    tickets = camera.Tickets(s.camera_seconds)
    custom_icons = icons.build(Path(s.custom_icon))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        import httpx

        app.state.http = httpx.AsyncClient(base_url=s.go2rtc_url, timeout=10)
        bridge.start(asyncio.get_running_loop())
        runner = asyncio.create_task(run_schedule())
        try:
            yield
        finally:
            runner.cancel()
            bridge.stop()
            await app.state.http.aclose()

    app = FastAPI(title="Coop door", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.hub, app.state.bridge, app.state.tickets, app.state.schedule = hub, bridge, tickets, sched

    async def send_command(action: str, source: str = "page") -> Optional[dict[str, Any]]:
        payload = COMMANDS[action]
        topic = f"{s.z2m_base}/{s.device}/set"
        if not bridge.publish(topic, payload):
            return None
        await hub.command_sent(action, s.command_timeout_s, source)
        return {"published": payload, "topic": topic}

    async def schedule_tick(now: Optional[datetime] = None) -> None:
        now = now or datetime.now(timezone.utc)
        for action in sched.due(now):
            c = hub.command
            if c and c["status"] == "pending" and c["action"] == action:
                sched.mark(action, f"skipped: {action} already waiting for the door", now)
            elif schedule.door_position(hub.state) == action:
                # OK toggles the door: pressing it again would undo the last command.
                sched.mark(action, f"skipped: the last confirmed command already did {action}", now)
            elif await send_command(action, "schedule"):
                sched.mark(action, "sent", now)
            else:
                log.warning("scheduled %s not sent: MQTT broker not connected; will retry", action)
                continue
            log.info("schedule %s: %s", action, sched.data["last"][action]["result"])

    async def run_schedule() -> None:
        while True:
            try:
                await schedule_tick()
            except Exception:  # keep the scheduler alive whatever happens
                log.exception("schedule check failed")
            await asyncio.sleep(15)
    app.state.schedule_tick = schedule_tick

    def authed(conn) -> bool:
        return sessions.valid(conn.cookies.get(auth.COOKIE_NAME))

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if request.method not in ("GET", "HEAD") and not auth.same_origin(
                request.headers.get("origin"), request.headers.get("host")):
            return JSONResponse({"detail": "cross-origin request refused"}, status_code=403)
        if path not in PUBLIC_PATHS and not authed(request):
            if path.startswith("/api/") or path.startswith("/cam/"):
                return JSONResponse({"detail": "login required"}, status_code=401)
            return RedirectResponse("/login", status_code=303)
        resp = await call_next(request)
        token = request.cookies.get(auth.COOKIE_NAME)
        if path != "/logout" and sessions.needs_refresh(token):
            set_session_cookie(resp, request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        return resp

    # ---------------------------------------------------------------- login
    def secure_cookie(request: Request) -> bool:
        if s.cookie_secure in ("true", "false"):
            return s.cookie_secure == "true"
        return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"

    def set_session_cookie(resp, request: Request) -> None:
        resp.set_cookie(auth.COOKIE_NAME, sessions.issue(), max_age=sessions.max_age_s, httponly=True,
                        secure=secure_cookie(request), samesite="lax", path="/")

    @app.get("/login")
    async def login_page(request: Request):
        if authed(request):
            return RedirectResponse("/", status_code=303)
        return FileResponse(STATIC_DIR / "login.html", headers={"Cache-Control": "no-store"})

    @app.post("/login")
    async def login(request: Request):
        key = client_key(request)
        wait = throttle.locked_for(key)
        if wait:
            return RedirectResponse(f"/login?locked={int(wait) + 1}", status_code=303)
        form = parse_qs((await request.body()).decode("utf-8", "replace"))
        password = (form.get("password") or [""])[0]
        if not auth.verify_password(password, s.password_hash):
            throttle.failure(key)
            await asyncio.sleep(0.5)
            log.warning("failed login from %s", key)
            return RedirectResponse("/login?failed=1", status_code=303)
        throttle.success(key)
        resp = RedirectResponse("/", status_code=303)
        set_session_cookie(resp, request)
        return resp

    @app.post("/logout")
    async def logout():
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie(auth.COOKIE_NAME, path="/")
        return resp

    # ------------------------------------------------------------------ PWA
    @app.get("/manifest.webmanifest")
    async def manifest():
        return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/sw.js")
    async def service_worker():
        return FileResponse(STATIC_DIR / "sw.js", media_type="text/javascript",
                            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

    @app.get("/icons/{name}")
    async def icon(name: str):
        if name not in icons.VARIANTS:
            raise HTTPException(404)
        headers = {"Cache-Control": "max-age=86400"}
        if custom_icons:
            return Response(custom_icons[name], media_type="image/png", headers=headers)
        return FileResponse(STATIC_DIR / "icons" / name, headers=headers)

    @app.get("/assets/{name}")
    async def asset(name: str):
        if name not in ASSETS:
            raise HTTPException(404)
        return FileResponse(STATIC_DIR / "assets" / name, media_type=ASSETS[name],
                            headers={"Cache-Control": "max-age=3600"})

    # ------------------------------------------------------------ dashboard
    @app.get("/")
    async def index():
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/config")
    async def config() -> dict[str, Any]:
        return {"stream_src": s.stream_src, "device": s.device, "camera_seconds": s.camera_seconds}

    @app.get("/api/status")
    async def status() -> dict[str, Any]:
        return hub.snapshot()

    @app.get("/api/battery")
    async def battery_history(hours: float = 24) -> dict[str, Any]:
        hours = min(max(hours, 1), history.KEEP_S / 3600)
        return {"hours": hours, "points": hub.battery.query(hours)}

    @app.post("/api/door/{action}")
    async def door(action: str, confirm: bool = False) -> dict[str, Any]:
        payload = COMMANDS.get(action)
        if payload is None:
            raise HTTPException(404, f"unknown action {action!r}")
        if action in NEEDS_CONFIRM and not confirm:
            raise HTTPException(400, "position reference requires confirm=true after checking the door visually")
        sent = await send_command(action)
        if sent is None:
            raise HTTPException(503, "MQTT broker not connected")
        return sent

    @app.get("/api/schedule")
    async def get_schedule() -> dict[str, Any]:
        return sched.view(datetime.now(timezone.utc))

    @app.put("/api/schedule")
    async def put_schedule(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("expected a JSON object")
            sched.update(body, datetime.now(timezone.utc))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return sched.view(datetime.now(timezone.utc))

    # ------------------------------------------------------------- dog door
    def pet_or_404() -> "petdoor.PetDoor":
        if not hub.pet:
            raise HTTPException(404, "no dog door configured (PET_TOPIC is empty)")
        return hub.pet

    @app.get("/api/pet/events")
    async def pet_events(limit: int = 50, kind: str = "") -> dict[str, Any]:
        pet = pet_or_404()
        kinds = {k for k in kind.split(",") if k} or None
        return {"rev": pet.rev, "events": pet.recent(min(max(limit, 1), 500), kinds)}

    @app.get("/api/pet/image/{event_id}")
    async def pet_image(event_id: str):
        p = pet_or_404().image_path(event_id)
        if not p:
            raise HTTPException(404)
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/pet/command")
    async def pet_command(request: Request) -> dict[str, Any]:
        pet = pet_or_404()
        try:
            cmd = petdoor.validate_command(await request.json())
        except ValueError as e:
            raise HTTPException(400, str(e))
        res = await pet.command(cmd, bridge.publish)
        log.info("dog door command %s: %s", cmd, res)
        return res

    async def ws_allowed(websocket: WebSocket) -> bool:
        if not authed(websocket) or not auth.same_origin(websocket.headers.get("origin"),
                                                          websocket.headers.get("host")):
            await websocket.close(code=4401)
            return False
        return True

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        if not await ws_allowed(websocket):
            return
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

    # --------------------------------------------------------------- camera
    @app.post("/api/camera/start")
    async def camera_start() -> dict[str, Any]:
        tid, expires = tickets.issue()
        return {"ticket": tid, "seconds": s.camera_seconds, "expires": expires}

    @app.post("/api/camera/stop")
    async def camera_stop(ticket: str = "") -> dict[str, bool]:
        tickets.revoke(ticket)
        return {"stopped": True}

    @app.get("/cam/{name}")
    async def camera_player(name: str, request: Request):
        if name not in camera.PLAYER_FILES:
            raise HTTPException(404)
        r = await request.app.state.http.get(f"/{name}")
        if r.status_code != 200:
            raise HTTPException(502, "camera service unavailable")
        return Response(r.content, media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.websocket("/cam/api/ws")
    async def camera_ws(websocket: WebSocket) -> None:
        if not await ws_allowed(websocket):
            return
        q = websocket.query_params
        left = tickets.remaining(q.get("ticket"))
        if q.get("src") != s.stream_src or left <= 0:
            await websocket.close(code=4403)  # unknown stream or viewing time used up
            return
        await websocket.accept()
        ws_base = "ws" + s.go2rtc_url[4:] if s.go2rtc_url.startswith("http") else s.go2rtc_url
        try:
            reason = await camera.pipe_websocket(websocket, f"{ws_base}/api/ws?src={s.stream_src}", left)
        except Exception as e:  # camera service down or connection lost
            log.warning("camera relay failed: %r", e)
            reason = "camera unavailable"
        log.info("camera stream ended: %s", reason)
        if reason != "client closed":
            try:
                await websocket.close(code=1000, reason=reason)
            except (RuntimeError, WebSocketDisconnect):
                pass  # the browser went away at the same moment

    return app


def _hash_password_cli() -> None:
    import getpass

    pw = getpass.getpass("New dashboard password: ")
    if len(pw) < 12:
        raise SystemExit("Use at least 12 characters: this page opens a door from the internet.")
    if pw != getpass.getpass("Repeat: "):
        raise SystemExit("Passwords differ.")
    print(auth.hash_password(pw))


if __name__ == "__main__" and sys.argv[1:] == ["hash-password"]:
    _hash_password_cli()
