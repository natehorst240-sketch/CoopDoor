"""Battery history: every report that carries a voltage, kept for KEEP_S on disk
(JSON lines) so the dashboard can graph charging and draining over days."""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("coopweb")

KEEP_S = 7 * 86400
MIN_GAP_S = 30          # ignore repeats faster than this (retained re-deliveries)
MAX_POINTS_OUT = 600    # downsample longer ranges to about this many points


class BatteryHistory:
    def __init__(self, path: Optional[Path]) -> None:
        self.path = path
        self.points: list[dict[str, Any]] = []
        self._lines_on_disk = 0
        # The broker re-sends the retained last report when we (re)connect; don't
        # store it again as a new reading if it matches the last saved one.
        self._first = True
        if path and path.exists():
            try:
                for line in path.read_text().splitlines():
                    try:
                        self.points.append(json.loads(line))
                    except ValueError:
                        continue
            except OSError as e:
                log.warning("battery history unreadable (%s): starting empty", e)
            self._lines_on_disk = len(self.points)
            self._prune(time.time())

    def add(self, state: dict[str, Any], now: Optional[float] = None) -> bool:
        mv = state.get("voltage")
        if not isinstance(mv, (int, float)) or mv <= 0:
            return False
        now = time.time() if now is None else now
        if self.points and now - self.points[-1]["t"] < MIN_GAP_S:
            return False
        p: dict[str, Any] = {"t": round(now), "mv": int(mv)}
        if isinstance(state.get("battery"), (int, float)):
            p["pct"] = state["battery"]
        if isinstance(state.get("usb_in_mv"), (int, float)):
            p["usb"] = int(state["usb_in_mv"])
        first, self._first = self._first, False
        if first and self.points and {k: v for k, v in self.points[-1].items() if k != "t"} == \
                {k: v for k, v in p.items() if k != "t"}:
            return False
        self.points.append(p)
        self._prune(now)
        self._append(p)
        return True

    def query(self, hours: float, now: Optional[float] = None) -> list[dict[str, Any]]:
        now = time.time() if now is None else now
        pts = [p for p in self.points if p["t"] >= now - hours * 3600]
        if len(pts) <= MAX_POINTS_OUT:
            return pts
        step = len(pts) / MAX_POINTS_OUT
        out = [pts[int(i * step)] for i in range(MAX_POINTS_OUT)]
        if out[-1] is not pts[-1]:
            out.append(pts[-1])  # always end on the latest reading
        return out

    def _prune(self, now: float) -> None:
        cut = now - KEEP_S
        if self.points and self.points[0]["t"] < cut:
            self.points = [p for p in self.points if p["t"] >= cut]

    def _append(self, p: dict[str, Any]) -> None:
        if not self.path:
            return
        try:
            # Rewrite when the file has grown to twice what is kept; otherwise append.
            if self._lines_on_disk >= 2 * max(len(self.points), 100):
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text("".join(json.dumps(x) + "\n" for x in self.points))
                tmp.replace(self.path)
                self._lines_on_disk = len(self.points)
            else:
                with self.path.open("a") as f:
                    f.write(json.dumps(p) + "\n")
                self._lines_on_disk += 1
        except OSError as e:
            log.warning("battery history not saved (%s)", e)
