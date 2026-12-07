"""Daily open/close times set on the dashboard. The server sends the command at
the set time; the door runs it at its next wake, like a button press on the page.

The interim C6 can only press the panel's OK button, which toggles the door, so
a scheduled command is skipped when the last confirmed command already put the
door in that position (sending it again would do the opposite)."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

log = logging.getLogger("coopweb")

ACTIONS = ("open", "close")
GRACE = timedelta(minutes=60)   # still send if the server was down at the set time, up to this late
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def default() -> dict[str, Any]:
    return {"tz": "UTC", **{a: {"enabled": False, "time": "07:00" if a == "open" else "20:00"} for a in ACTIONS},
            "last": {}}


class Schedule:
    def __init__(self, path: Optional[Path]) -> None:
        self.path = path
        self.data = default()
        if path and path.exists():
            try:
                loaded = json.loads(path.read_text())
                self.data.update({k: v for k, v in loaded.items() if k in self.data})
            except (OSError, ValueError) as e:
                log.warning("schedule unreadable (%s): starting with it off", e)

    @property
    def tz(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.data["tz"])
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo("UTC")

    def _at(self, action: str, day: datetime) -> datetime:
        h, m = map(int, self.data[action]["time"].split(":"))
        return day.replace(hour=h, minute=m, second=0, microsecond=0)

    def update(self, body: dict[str, Any], now: datetime) -> None:
        """Validate and store new settings. Raises ValueError with a message for the user."""
        tz = body.get("tz", self.data["tz"])
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            raise ValueError(f"unknown time zone {tz!r}")
        new = {}
        for a in ACTIONS:
            item = body.get(a) or {}
            t = item.get("time", self.data[a]["time"])
            if not isinstance(t, str) or not TIME_RE.match(t):
                raise ValueError(f"{a} time must be HH:MM")
            new[a] = {"enabled": bool(item.get("enabled", False)), "time": t}
        if new["open"]["enabled"] and new["close"]["enabled"] and new["open"]["time"] == new["close"]["time"]:
            raise ValueError("open and close need different times")
        self.data.update(tz=tz, **new)
        # A time that has already passed today starts tomorrow: saving 07:00 at 07:10
        # must not open the door right away.
        local = now.astimezone(self.tz)
        for a in ACTIONS:
            if local >= self._at(a, local) and self.data["last"].get(a, {}).get("date") != local.date().isoformat():
                self.data["last"][a] = {"date": local.date().isoformat(), "result": "starts tomorrow", "at": None}
        self.save()

    def due(self, now: datetime) -> list[str]:
        """Actions whose time has come today and that have not run today."""
        local = now.astimezone(self.tz)
        today = local.date().isoformat()
        out = []
        for a in ACTIONS:
            if not self.data[a]["enabled"] or self.data["last"].get(a, {}).get("date") == today:
                continue
            at = self._at(a, local)
            if at <= local < at + GRACE:
                out.append(a)
        return out

    def mark(self, action: str, result: str, now: datetime) -> None:
        local = now.astimezone(self.tz)
        self.data["last"][action] = {"date": local.date().isoformat(), "result": result,
                                     "at": round(now.timestamp())}
        self.save()

    def next_run(self, now: datetime) -> Optional[dict[str, Any]]:
        local = now.astimezone(self.tz)
        best = None
        for a in ACTIONS:
            if not self.data[a]["enabled"]:
                continue
            at = self._at(a, local)
            if self.data["last"].get(a, {}).get("date") == local.date().isoformat() or at + GRACE <= local:
                at = self._at(a, local + timedelta(days=1))
            if best is None or at < best[1]:
                best = (a, at)
        return {"action": best[0], "at": round(best[1].timestamp())} if best else None

    def view(self, now: datetime) -> dict[str, Any]:
        return {**self.data, "next": self.next_run(now)}

    def save(self) -> None:
        if not self.path:
            return
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data))
            tmp.replace(self.path)
        except OSError as e:
            log.warning("schedule not saved (%s)", e)


def door_position(state: dict[str, Any]) -> Optional[str]:
    """Where the last confirmed command left the door: 'open', 'close' or None (unknown)."""
    ds = state.get("door_state")
    if ds in ("open", "opening"):        # Rev D reports its real state
        return "open"
    if ds in ("closed", "closing"):
        return "close"
    if state.get("ack") in ACTIONS and state.get("ack_result") == "done":   # interim C6
        return state["ack"]
    return None
