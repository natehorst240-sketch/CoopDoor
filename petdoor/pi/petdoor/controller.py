"""Serial link to the motor controller (see SETUP.md, "Controller protocol").

Pi -> controller, one ASCII line each, ending in \\n:
    OPEN | CLOSE | STOP | STATUS | PING
Controller -> Pi:
    STATE <door> [key=value ...]   on every change and in reply to STATUS
    PONG                           reply to PING
    OK <command> | ERR <command> <reason>
<door> is one of: closed opening open closing stopped obstructed fault unknown
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

log = logging.getLogger("petdoor.controller")

DOOR_STATES = {"closed", "opening", "open", "closing", "stopped", "obstructed", "fault", "unknown"}
COMMANDS = {"OPEN", "CLOSE", "STOP", "STATUS", "PING"}


def parse_line(line: str) -> Optional[tuple[str, dict]]:
    """Returns ("state", {"door": ..., extra...}) / ("pong", {}) / ("ok"|"err", {...}) or None."""
    parts = line.strip().split()
    if not parts:
        return None
    head = parts[0].upper()
    if head == "STATE" and len(parts) >= 2 and parts[1].lower() in DOOR_STATES:
        extra = {}
        for p in parts[2:]:
            if "=" in p:
                k, v = p.split("=", 1)
                extra[k.lower()] = v
        return "state", {"door": parts[1].lower(), **extra}
    if head == "PONG":
        return "pong", {}
    if head == "OK" and len(parts) >= 2:
        return "ok", {"command": parts[1].upper()}
    if head == "ERR" and len(parts) >= 2:
        return "err", {"command": parts[1].upper(), "reason": " ".join(parts[2:])}
    return None


class Link:
    """Owns the serial port: a reader thread, a heartbeat, and send()."""

    def __init__(self, port, on_state: Callable[[dict], None], on_online: Callable[[bool], None],
                 on_error: Callable[[str, str], None] = lambda c, r: None,
                 ping_s: float = 5.0, offline_after_s: float = 15.0) -> None:
        self.port = port                      # a pyserial Serial (or anything with readline/write)
        self.on_state, self.on_online, self.on_error = on_state, on_online, on_error
        self.ping_s, self.offline_after_s = ping_s, offline_after_s
        self.last_heard = 0.0
        self.online = False
        self._wlock = threading.Lock()
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._reader, name="ctl-read", daemon=True).start()
        threading.Thread(target=self._heartbeat, name="ctl-ping", daemon=True).start()
        self.send("STATUS")

    def stop(self) -> None:
        self._stop.set()

    def send(self, command: str) -> bool:
        command = command.upper()
        if command not in COMMANDS:
            raise ValueError(command)
        try:
            with self._wlock:
                self.port.write((command + "\n").encode())
                self.port.flush()
            return True
        except Exception as e:
            log.warning("serial write failed: %r", e)
            return False

    def _heard(self) -> None:
        self.last_heard = time.monotonic()
        if not self.online:
            self.online = True
            self.on_online(True)

    def _reader(self) -> None:
        while not self._stop.is_set():
            try:
                raw = self.port.readline()
            except Exception as e:
                log.warning("serial read failed: %r", e)
                time.sleep(1)
                continue
            if not raw:
                continue
            msg = parse_line(raw.decode("ascii", "replace"))
            if msg is None:
                log.debug("ignored line %r", raw)
                continue
            self._heard()
            kind, data = msg
            if kind == "state":
                self.on_state(data)
            elif kind == "err":
                self.on_error(data["command"], data["reason"])

    def _heartbeat(self) -> None:
        while not self._stop.wait(self.ping_s):
            self.send("PING")
            if self.online and time.monotonic() - self.last_heard > self.offline_after_s:
                self.online = False
                self.on_online(False)


class MockPort:
    """Pretend controller for bench tests: answers like a real one and takes
    travel_s to move. Use with --mock-controller."""

    def __init__(self, travel_s: float = 3.0) -> None:
        self.travel_s = travel_s
        self.door = "closed"
        self._out: list[bytes] = []
        self._cv = threading.Condition()
        self._move: Optional[threading.Timer] = None

    def _emit(self, line: str) -> None:
        with self._cv:
            self._out.append((line + "\n").encode())
            self._cv.notify_all()

    def _set(self, door: str) -> None:
        self.door = door
        self._emit(f"STATE {door}")

    def write(self, data: bytes) -> None:
        cmd = data.decode().strip().upper()
        if cmd == "PING":
            self._emit("PONG")
        elif cmd == "STATUS":
            self._emit(f"STATE {self.door}")
        elif cmd in ("OPEN", "CLOSE"):
            target, moving = ("open", "opening") if cmd == "OPEN" else ("closed", "closing")
            self._emit(f"OK {cmd}")
            if self.door != target:
                if self._move:
                    self._move.cancel()
                self._set(moving)
                self._move = threading.Timer(self.travel_s, self._set, (target,))
                self._move.daemon = True
                self._move.start()
        elif cmd == "STOP":
            if self._move:
                self._move.cancel()
            self._emit("OK STOP")
            if self.door in ("opening", "closing"):
                self._set("stopped")

    def flush(self) -> None:
        pass

    def readline(self) -> bytes:
        with self._cv:
            self._cv.wait_for(lambda: self._out, timeout=1.0)
            return self._out.pop(0) if self._out else b""
