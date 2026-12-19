"""When to open and close the door. Pure logic, no I/O: every input carries
its own timestamp and every call returns the commands to send, so the rules
can be tested without hardware.

Modes
  auto    opens when the camera recognises the dog or an enabled paw button is
          pressed, then closes again once nobody has triggered it for hold_open_s
  locked  never opens by itself; camera and paw buttons are ignored
  open    held open
A dashboard "open now" works in every mode and closes again after manual_hold_s
(except in open mode, which keeps it open).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

MODES = ("auto", "locked", "open")
# Controller door states (see SETUP.md, controller protocol).
OPENISH = {"open", "opening"}
CLOSEDISH = {"closed", "closing"}


@dataclass
class Decision:
    command: Optional[str] = None          # "open" | "close" | None
    event: Optional[dict] = None           # what happened, for the dashboard log


@dataclass
class Policy:
    hold_open_s: float = 12.0              # auto: close this long after the last trigger
    manual_hold_s: float = 60.0            # dashboard "open now": close after this
    retry_close_s: float = 15.0            # after an obstruction, try closing again after this
    max_close_tries: int = 3
    mode: str = "auto"
    paw_enabled: dict[str, bool] = field(default_factory=dict)

    door: str = "unknown"                  # last state reported by the controller
    controller_online: bool = False
    close_at: Optional[float] = None       # when the door should close next (None = not planned)
    close_tries: int = 0
    gave_up: bool = False                  # closing failed max_close_tries times
    hold_open_resend_s: float = 10.0       # open mode: resend OPEN at most this often
    _last_hold_open: float = -1e9
    _synced: bool = False                  # seen a door state since start / since the controller came back

    # ------------------------------------------------------------ inputs
    def set_mode(self, mode: str, now: float) -> Decision:
        if mode not in MODES:
            raise ValueError(f"unknown mode {mode!r}")
        old, self.mode = self.mode, mode
        self.gave_up, self.close_tries = False, 0
        ev = {"kind": "mode", "detail": f"{old} -> {mode}"}
        if mode == "open":
            self.close_at = None
            return Decision("open", ev)
        if mode == "locked":
            self.close_at = None
            return Decision("close", ev)
        # auto: close soon if it was left open
        if self.door in OPENISH or old == "open":
            self.close_at = now + self.hold_open_s
        return Decision(None, ev)

    def set_paw(self, button: str, enabled: bool) -> Decision:
        self.paw_enabled[button] = bool(enabled)
        return Decision(None, {"kind": "setting", "detail": f"paw button {button} {'on' if enabled else 'off'}"})

    def recognized(self, now: float, score: float) -> Decision:
        ev = {"kind": "recognized", "score": round(score, 3)}
        if self.mode == "locked":
            ev["decision"] = "locked: not opened"
            return Decision(None, ev)
        if self.mode == "open":
            ev["decision"] = "already held open"
            return Decision(None, ev)
        return self._open_for(now, self.hold_open_s, ev)

    def paw(self, now: float, button: str) -> Decision:
        ev = {"kind": "paw", "button": button}
        if self.mode == "locked":
            ev["decision"] = "locked: not opened"
            return Decision(None, ev)
        if not self.paw_enabled.get(button, False):
            ev["decision"] = "button turned off: not opened"
            return Decision(None, ev)
        if self.mode == "open":
            ev["decision"] = "already held open"
            return Decision(None, ev)
        return self._open_for(now, self.hold_open_s, ev)

    def manual(self, now: float, action: str) -> Decision:
        ev = {"kind": "manual", "detail": action}
        if action == "open":
            if self.mode == "open":
                ev["decision"] = "already held open"
                return Decision(None, ev)
            return self._open_for(now, self.manual_hold_s, ev)
        if action == "close":
            self.close_at = None
            self.gave_up, self.close_tries = False, 0
            if self.mode == "open":
                self.mode = "auto"   # otherwise open mode would reopen it straight away
                ev["decision"] = "closing; mode switched from open to auto"
            ev.setdefault("decision", "closing")
            return Decision("close", ev)
        raise ValueError(f"unknown manual action {action!r}")

    def dog_still_here(self, now: float) -> None:
        """The recognised dog is still in view: don't close on him."""
        if self.close_at is not None and self.mode != "open":
            self.close_at = max(self.close_at, now + self.hold_open_s)

    def link(self, online: bool) -> None:
        """Controller link up/down. After it comes back, the next door state is
        checked against the mode again (the controller may have restarted)."""
        self.controller_online = online
        if not online:
            self._synced = False

    def door_state(self, now: float, state: str) -> Decision:
        d = self._door_state(now, state)
        if not self._synced:
            self._synced = True
            if d.command is None:
                d = self._resync(now, state, d)
        return d

    def _resync(self, now: float, state: str, d: Decision) -> Decision:
        """First door state after a (re)start: the saved mode decides what the
        door should be doing, since no deadline survived the restart."""
        if state in CLOSEDISH or state == "fault" or self.mode == "open":
            return d
        if self.mode == "locked":
            return Decision("close", {"kind": "info", "detail": f"door {state} on start in locked mode: closing"})
        if self.close_at is None and not self.gave_up:
            self.close_at = now + self.hold_open_s
        return d

    def _door_state(self, now: float, state: str) -> Decision:
        prev, self.door = self.door, state
        if state == "obstructed" and prev != "obstructed":
            self.close_tries += 1
            if self.close_tries >= self.max_close_tries:
                self.gave_up, self.close_at = True, None
                return Decision(None, {"kind": "alert",
                                       "detail": f"door blocked {self.close_tries} times: stopped trying to close"})
            if self.mode != "open":
                self.close_at = now + self.retry_close_s
            return Decision(None, {"kind": "alert", "detail": "door blocked while closing; will retry"})
        if state == "closed":
            self.close_tries, self.gave_up = 0, False
            if self.mode != "open":
                self.close_at = None
        if state == "fault" and prev != "fault":
            self.close_at = None
            return Decision(None, {"kind": "alert", "detail": "controller reports a fault"})
        return Decision()

    def tick(self, now: float) -> Decision:
        if (self.mode == "open" and self.controller_online and self.door in CLOSEDISH | {"stopped", "unknown"}
                and now - self._last_hold_open >= self.hold_open_resend_s):
            self._last_hold_open = now
            return Decision("open")
        if self.close_at is not None and now >= self.close_at:
            self.close_at = None
            if self.door not in CLOSEDISH:
                return Decision("close", {"kind": "auto_close"})
        return Decision()

    # ------------------------------------------------------------ helpers
    def _open_for(self, now: float, hold: float, ev: dict) -> Decision:
        self.gave_up, self.close_tries = False, 0
        self.close_at = max(self.close_at or 0, now + hold)
        ev["decision"] = "opened" if self.controller_online else "controller offline: not opened"
        return Decision("open" if self.controller_online else None, ev)
