"""Dog door (Raspberry Pi) on the dashboard: status, event log with snapshots,
labelling, and commands, all over MQTT under <base>/ (see petdoor/pi/petdoor/link.py).

Commands are sent with an id and the time; the Pi answers on <base>/ack and the
API call waits a few seconds for that answer.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from collections import deque
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

log = logging.getLogger("coopweb.petdoor")

EVENT_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
MODES = {"auto", "locked", "open"}
LABELS = {"him", "not_him", None}
SETTINGS = {"threshold": (0.30, 0.99), "margin": (0.0, 0.5), "hold_open_s": (3.0, 300.0)}
MAX_IMAGE = 512 * 1024


def validate_command(body: Any) -> dict[str, Any]:
    """Only the commands the Pi understands, checked before they go out."""
    if not isinstance(body, dict) or len(body) != 1:
        raise ValueError("send exactly one command")
    (k, v), = body.items()
    if k == "mode":
        if v not in MODES:
            raise ValueError("mode must be auto, locked or open")
    elif k == "door":
        if v not in ("open", "close"):
            raise ValueError("door must be open or close")
    elif k == "paw":
        if not isinstance(v, dict) or not v or not all(
                isinstance(n, str) and len(n) <= 40 and isinstance(on, bool) for n, on in v.items()):
            raise ValueError("paw must map button names to true/false")
    elif k == "label":
        if not isinstance(v, dict) or not EVENT_ID.match(str(v.get("event", ""))) or v.get("as") not in LABELS:
            raise ValueError("label needs an event id and as = him, not_him or null")
        v = {"event": v["event"], "as": v.get("as")}
    elif k == "settings":
        if not isinstance(v, dict) or not v:
            raise ValueError("settings must be an object")
        for name, val in v.items():
            if name not in SETTINGS or isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError(f"setting {name!r} not allowed")
            lo, hi = SETTINGS[name]
            if not lo <= val <= hi:
                raise ValueError(f"{name} must be {lo}..{hi}")
    elif k == "ir":
        if v not in ("auto", "on", "off"):
            raise ValueError("ir must be auto, on or off")
    elif k == "forget_training":
        if v is not True:
            raise ValueError("forget_training must be true")
    else:
        raise ValueError(f"unknown command {k!r}")
    return {k: v}


class PetDoor:
    """All methods run on the event loop."""

    def __init__(self, base: str, data_dir: Optional[Path], changed: Callable[[], Awaitable[None]],
                 keep_events: int = 1000) -> None:
        self.base = base.rstrip("/")
        self.changed = changed
        self.keep = keep_events
        self.state: dict[str, Any] = {}
        self.availability: Optional[str] = None
        self.updated: Optional[float] = None
        self.events: deque[dict[str, Any]] = deque(maxlen=keep_events)
        self.labels: dict[str, Optional[str]] = {}
        self.rev = 0                                   # bumps on every new event or label
        self._waiting: dict[str, asyncio.Future] = {}
        self.dir = data_dir / "pet" if data_dir else None
        if self.dir:
            (self.dir / "img").mkdir(parents=True, exist_ok=True)
            self._load()

    # ---------------------------------------------------------- persistence
    def _load(self) -> None:
        try:
            for line in (self.dir / "events.jsonl").read_text().splitlines():
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict) and EVENT_ID.match(str(ev.get("id", ""))):
                    self.events.append(ev)
        except OSError:
            pass
        try:
            self.labels = json.loads((self.dir / "labels.json").read_text())
        except (OSError, ValueError):
            self.labels = {}
        self._prune()

    def _prune(self) -> None:
        if not self.dir:
            return
        keep = {e["id"] for e in self.events}
        for f in (self.dir / "img").glob("*.jpg"):
            if f.stem not in keep:
                f.unlink(missing_ok=True)
        self.labels = {k: v for k, v in self.labels.items() if k in keep}
        tmp = self.dir / "events.jsonl.tmp"
        tmp.write_text("".join(json.dumps(e) + "\n" for e in self.events))
        tmp.replace(self.dir / "events.jsonl")
        self._save_labels()

    def _save_labels(self) -> None:
        if self.dir:
            tmp = self.dir / "labels.json.tmp"
            tmp.write_text(json.dumps(self.labels))
            tmp.replace(self.dir / "labels.json")

    def image_path(self, event_id: str) -> Optional[Path]:
        if not self.dir or not EVENT_ID.match(event_id):
            return None
        p = self.dir / "img" / f"{event_id}.jpg"
        return p if p.is_file() else None

    # ---------------------------------------------------------- from MQTT
    async def on_state(self, payload: dict[str, Any]) -> None:
        self.state = payload
        self.updated = time.time()
        await self.changed()

    async def on_availability(self, value: str) -> None:
        self.availability = value
        await self.changed()

    async def on_event(self, ev: dict[str, Any]) -> None:
        if not EVENT_ID.match(str(ev.get("id", ""))):
            return
        ev = {k: v for k, v in ev.items() if isinstance(k, str)}
        ev["received"] = round(time.time(), 1)
        full = len(self.events) == self.events.maxlen
        self.events.append(ev)
        if self.dir:
            with open(self.dir / "events.jsonl", "a") as f:
                f.write(json.dumps(ev) + "\n")
            if full and self.rev % 100 == 0:
                self._prune()
        self.rev += 1
        await self.changed()

    async def on_image(self, event_id: str, data: bytes) -> None:
        if self.dir and EVENT_ID.match(event_id) and 0 < len(data) <= MAX_IMAGE and data[:2] == b"\xff\xd8":
            (self.dir / "img" / f"{event_id}.jpg").write_bytes(data)
            self.rev += 1
            await self.changed()

    async def on_ack(self, ack: dict[str, Any]) -> None:
        fut = self._waiting.pop(str(ack.get("id")), None)
        if fut and not fut.done():
            fut.set_result(ack)

    # ---------------------------------------------------------- to the Pi
    async def command(self, cmd: dict[str, Any], publish: Callable[[str, dict], bool],
                      wait_s: float = 6.0) -> dict[str, Any]:
        cid = secrets.token_hex(4)
        fut = asyncio.get_running_loop().create_future()
        self._waiting[cid] = fut
        if not publish(f"{self.base}/set", {"id": cid, "at": round(time.time(), 1), **cmd}):
            self._waiting.pop(cid, None)
            return {"ok": False, "detail": "MQTT broker not connected"}
        try:
            ack = await asyncio.wait_for(fut, wait_s)
        except asyncio.TimeoutError:
            self._waiting.pop(cid, None)
            return {"ok": False, "detail": "no answer from the dog door (offline?)"}
        if ack.get("ok") and "label" in cmd:
            self.labels[cmd["label"]["event"]] = cmd["label"]["as"]
            if cmd["label"]["as"] is None:
                self.labels.pop(cmd["label"]["event"], None)
            self._save_labels()
            self.rev += 1
            await self.changed()
        if ack.get("ok") and "forget_training" in cmd:
            self.labels = {}
            self._save_labels()
            self.rev += 1
            await self.changed()
        return {"ok": bool(ack.get("ok")), "detail": str(ack.get("detail", ""))}

    # ---------------------------------------------------------- views
    def view(self) -> dict[str, Any]:
        return {"state": self.state, "availability": self.availability, "updated": self.updated, "rev": self.rev}

    def recent(self, limit: int = 50, kinds: Optional[set[str]] = None) -> list[dict[str, Any]]:
        out = []
        for ev in reversed(self.events):
            if kinds and ev.get("kind") not in kinds:
                continue
            out.append({**ev, "label": self.labels.get(ev["id"]),
                        "has_image": self.image_path(ev["id"]) is not None})
            if len(out) >= limit:
                break
        return out


def topics(base: str) -> list[str]:
    b = base.rstrip("/")
    return [f"{b}/state", f"{b}/availability", f"{b}/event", f"{b}/event/+/jpg", f"{b}/ack"]


def route(pet: PetDoor, topic: str, payload: bytes) -> Optional[Callable[[], Awaitable[None]]]:
    """MQTT message -> coroutine factory to run on the loop (None = not ours / unusable)."""
    b = pet.base
    if not topic.startswith(b + "/"):
        return None
    sub = topic[len(b) + 1:]
    if sub.startswith("event/") and sub.endswith("/jpg"):
        eid = sub[len("event/"):-len("/jpg")]
        return lambda: pet.on_image(eid, payload)
    if sub == "availability":
        text = payload.decode("utf-8", "replace").strip()
        return lambda: pet.on_availability(text)
    try:
        obj = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    return {"state": lambda: pet.on_state(obj), "event": lambda: pet.on_event(obj),
            "ack": lambda: pet.on_ack(obj)}.get(sub)
