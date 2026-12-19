"""Ties it together: camera loop, paw buttons, controller link, MQTT, and the
Brain thread that owns all decisions (one queue, so no races between them)."""
from __future__ import annotations

import argparse
import collections
import logging
import queue
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from PIL import Image

from . import vision
from .ir import IrLight
from .config import Config, Runtime
from .policy import Policy
from .recognizer import Gallery

log = logging.getLogger("petdoor")
VERSION = "0.1"


def new_event_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)


# ------------------------------------------------------------------ vision
@dataclass
class Visit:
    id: str
    start: float
    last_seen: float
    frames: int = 0
    best_him: float = 0.0
    best_not: float = 0.0
    triggered: bool = False
    matches: collections.deque = field(default_factory=lambda: collections.deque(maxlen=10))
    crops: list = field(default_factory=list)          # [(quality, t, Image)]
    snapshot: Optional[bytes] = None
    snap_quality: float = -1.0


class VisionLoop:
    """Runs in its own thread. Puts ("recognized", ...), ("dog_here",) and
    ("visit_end", ...) on the brain's queue."""

    def __init__(self, cfg: Config, camera, detector, embed: Callable[[Image.Image], Any],
                 gallery: Gallery, q: queue.Queue, ir: Optional[IrLight] = None) -> None:
        v = cfg["vision"]
        self.cam, self.det, self.embed, self.gallery, self.q = camera, detector, embed, gallery, q
        self.min_box = v["min_box_fraction"]
        self.confirm_frames, self.confirm_window = int(v["confirm_frames"]), float(v["confirm_window_s"])
        self.visit_gap, self.crops_per_visit = float(v["visit_gap_s"]), int(v["crops_per_visit"])
        self.check_every = float(v["check_every_s"])
        self.motion = vision.Motion()
        self.timer = vision.Timer()
        self.visit: Optional[Visit] = None
        self.last_check = 0.0
        self.fps = 0.0
        self.camera_ok = True
        self.ir = ir
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        last = time.monotonic()
        while not self._stop.is_set():
            try:
                with self.timer("capture"):
                    frame = self.cam.frame()
                self.camera_ok = True
                if self.ir:
                    self.ir.update(getattr(self.cam, "lux", None), time.time())
            except Exception as e:
                self.camera_ok = False
                log.error("camera read failed: %r", e)
                time.sleep(2)
                continue
            try:
                self.step(frame, time.time())
            except Exception:
                log.exception("vision step failed")
            now = time.monotonic()
            self.fps = round(0.9 * self.fps + 0.1 / max(now - last, 1e-3), 2)
            last = now

    def step(self, frame: Image.Image, now: float) -> None:
        moved = self.motion.moved(frame)
        if not (moved or self.visit or now - self.last_check >= self.check_every):
            return
        self.last_check = now
        with self.timer("detect"):
            boxes = [b for b in self.det.detect(frame) if b.area >= self.min_box]
        if boxes:
            self._dog(frame, boxes[0], now)
        elif self.visit and now - self.visit.last_seen > self.visit_gap:
            self._end_visit()

    def _dog(self, frame: Image.Image, b: vision.Box, now: float) -> None:
        v = self.visit
        if v is None:
            v = self.visit = Visit(new_event_id(), now, now)
        v.frames += 1
        v.last_seen = now
        c = vision.crop(frame, b)
        with self.timer("embed"):
            e = self.embed(c)
        m = self.gallery.score(e)
        v.best_him, v.best_not = max(v.best_him, m.s_him), max(v.best_not, m.s_not)
        quality = b.score * b.area
        # keep a few good crops, at least half a second apart, for labelling later
        if all(abs(now - t) >= 0.5 for _, t, _ in v.crops):
            v.crops.append((quality, now, c))
            v.crops.sort(key=lambda x: x[0], reverse=True)
            del v.crops[self.crops_per_visit:]
        label = f"dog {b.score:.2f}  him {m.s_him:.2f}  not {m.s_not:.2f}" + ("" if m.ready else "  (training)")
        if quality > v.snap_quality:
            v.snap_quality = quality
            v.snapshot = vision.jpeg(vision.annotate(frame, b, label), 70)
        if m.match:
            v.matches.append(now)
            if not v.triggered and sum(1 for t in v.matches if now - t <= self.confirm_window) >= self.confirm_frames:
                v.triggered = True
                snap = vision.jpeg(vision.annotate(frame, b, label, (57, 255, 20)), 70)
                self.q.put(("recognized", v.id, m.s_him, m.s_not, snap))
            elif v.triggered:
                self.q.put(("dog_here",))

    def _end_visit(self) -> None:
        v, self.visit = self.visit, None
        crops = [vision.jpeg(c, 85) for _, _, c in sorted(v.crops, key=lambda x: x[1])]
        try:
            self.gallery.add_visit(v.id, crops)
        except Exception:
            log.exception("could not keep crops for %s", v.id)
        self.q.put(("visit_end", {"id": v.id, "triggered": v.triggered, "frames": v.frames,
                                  "seconds": round(v.last_seen - v.start, 1), "s_him": round(v.best_him, 3),
                                  "s_not": round(v.best_not, 3), "crops": len(crops)}, v.snapshot))

    def stats(self) -> dict:
        return {"fps": self.fps, "ms": dict(self.timer.ms), "camera_ok": self.camera_ok,
                "visit": self.visit.id if self.visit else None, **(self.ir.stats() if self.ir else {})}


# ------------------------------------------------------------------ brain
class Brain:
    def __init__(self, cfg: Config, runtime: Runtime, gallery: Gallery, send: Callable[[str], bool],
                 publish_json: Callable[..., None], publish_bytes: Callable[[str, bytes], None],
                 stats: Callable[[], dict] = dict, ir: Optional[IrLight] = None) -> None:
        d = cfg["door"]
        self.cfg, self.rt, self.gallery = cfg, runtime, gallery
        self.send, self.publish_json, self.publish_bytes, self.stats = send, publish_json, publish_bytes, stats
        self.ir = ir
        self.policy = Policy(hold_open_s=runtime.hold_open_s, manual_hold_s=d["manual_hold_s"],
                             retry_close_s=d["retry_close_s"], max_close_tries=int(d["max_close_tries"]),
                             mode=runtime.mode, paw_enabled=dict(runtime.paw))
        self.q: queue.Queue = queue.Queue()
        self.started = time.time()
        self.check = gallery.check()
        self.last_event: Optional[dict] = None
        self._dirty = True
        self._last_state = 0.0

    # ---------------------------------------------------------- inputs (any thread)
    def put(self, *item) -> None:
        self.q.put(item)

    # ---------------------------------------------------------- loop
    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                item = self.q.get(timeout=0.2)
            except queue.Empty:
                item = None
            now = time.time()
            if item:
                try:
                    self.handle(item, now)
                except Exception:
                    log.exception("brain failed on %r", item[0])
            self.apply(self.policy.tick(now), now)
            if self._dirty or now - self._last_state >= 30:
                self.publish_state(now)

    def handle(self, item: tuple, now: float) -> None:
        kind = item[0]
        if kind == "recognized":
            _, vid, s_him, s_not, snap = item
            dec = self.policy.recognized(now, s_him)
            dec.event.update(s_not=round(s_not, 3))
            self.apply(dec, now, event_id=vid, image=snap)
        elif kind == "dog_here":
            self.policy.dog_still_here(now)
        elif kind == "visit_end":
            _, info, snap = item
            if info["triggered"]:
                return            # already reported when it was recognised
            if not self.gallery.ready:
                why = f"not trained yet ({self.gallery.counts()['him']}/{self.gallery.min_visits} visits of him labelled)"
            else:
                why = "not recognised"
            self.emit({"kind": "dog", "decision": why, **{k: info[k] for k in ("s_him", "s_not", "seconds")}},
                      now, event_id=info["id"], image=snap, labelable=info["crops"] > 0)
        elif kind == "paw":
            self.apply(self.policy.paw(now, item[1]), now)
        elif kind == "ctl_state":
            self.apply(self.policy.door_state(now, item[1]["door"]), now)
            self._dirty = True
        elif kind == "ctl_online":
            self.policy.link(item[1])
            self.emit({"kind": "alert" if not item[1] else "info",
                       "detail": "controller " + ("online" if item[1] else "OFFLINE")}, now)
        elif kind == "ctl_error":
            self.emit({"kind": "alert", "detail": f"controller refused {item[1]}: {item[2]}"}, now)
        elif kind == "cmd":
            self.command(item[1], now)
        elif kind == "mqtt_up":
            self._dirty = True

    def apply(self, dec, now: float, event_id: Optional[str] = None, image: Optional[bytes] = None) -> None:
        if dec.command:
            ok = self.send(dec.command.upper())
            if not ok and dec.event is not None:
                dec.event["decision"] = f"{dec.event.get('decision', '')} (serial write failed)".strip()
        if dec.event is not None:
            self.emit(dec.event, now, event_id=event_id, image=image, labelable=event_id is not None)
        if dec.command or dec.event:
            self._dirty = True

    def emit(self, ev: dict, now: float, event_id: Optional[str] = None, image: Optional[bytes] = None,
             labelable: bool = False) -> None:
        ev = {"id": event_id or new_event_id(), "t": round(now, 1), **ev,
              "image": image is not None, "labelable": labelable}
        log.info("event %s", ev)
        self.last_event = ev
        self.publish_json("event", ev)
        if image:
            self.publish_bytes(f"event/{ev['id']}/jpg", image)
        self._dirty = True

    # ---------------------------------------------------------- dashboard commands
    def command(self, c: dict, now: float) -> None:
        cid = c.get("id")
        try:
            detail = self._command(c, now)
            ok = True
        except (ValueError, KeyError) as e:
            ok, detail = False, str(e).strip("'\"")
        if cid:
            self.publish_json("ack", {"id": cid, "ok": ok, "detail": detail})
        self._dirty = True

    def _command(self, c: dict, now: float) -> str:
        at = c.get("at")
        if "door" in c:
            # A door command that sat somewhere for a minute is stale: don't open late.
            if isinstance(at, (int, float)) and abs(now - at) > 60 and now > 1.7e9:
                raise ValueError("command too old, not run")
            self.apply(self.policy.manual(now, c["door"]), now)
            if self.rt.mode != self.policy.mode:      # a close in open mode drops to auto: keep that
                self.rt.mode = self.policy.mode
                self.rt.save()
            return f"door {c['door']}"
        if "mode" in c:
            self.apply(self.policy.set_mode(c["mode"], now), now)
            self.rt.mode = self.policy.mode
            self.rt.save()
            return f"mode {c['mode']}"
        if "paw" in c:
            for name, on in dict(c["paw"]).items():
                if name not in self.rt.paw:
                    raise ValueError(f"no paw button called {name}")
                self.apply(self.policy.set_paw(name, bool(on)), now)
                self.rt.paw[name] = bool(on)
            self.rt.save()
            return "paw buttons updated"
        if "label" in c:
            lab = c["label"]
            where = self.gallery.label(str(lab["event"]), lab.get("as"))
            self.check = self.gallery.check()
            return f"{lab['event']} {where}"
        if "settings" in c:
            for k, v in dict(c["settings"]).items():
                self.rt.set(k, v)
            self.gallery.threshold, self.gallery.margin = self.rt.threshold, self.rt.margin
            self.policy.hold_open_s = self.rt.hold_open_s
            self.rt.save()
            self.check = self.gallery.check()
            return "settings saved"
        if "ir" in c:
            if not self.ir or not self.ir.present:
                raise ValueError("no IR light wired (set [ir] gpio in config.toml)")
            self.ir.set_mode(str(c["ir"]), now)
            self.rt.ir_mode = self.ir.mode
            self.rt.save()
            return f"IR light {self.ir.mode}"
        if c.get("forget_training"):
            self.gallery.forget()
            self.check = self.gallery.check()
            return "all labels removed"
        if c.get("refresh"):
            return "ok"
        raise ValueError("unknown command")

    # ---------------------------------------------------------- state
    def publish_state(self, now: float) -> None:
        p = self.policy
        counts = self.gallery.counts()
        st = {
            "dog_name": self.cfg["dog_name"], "version": VERSION,
            "mode": p.mode, "door": p.door, "controller_online": p.controller_online,
            "paw": dict(p.paw_enabled),
            "close_in_s": round(p.close_at - now) if p.close_at else None,
            "gave_up_closing": p.gave_up, "hold_open_s": p.hold_open_s,
            "recognizer": {"ready": self.gallery.ready, "him": counts["him"], "not_him": counts["not_him"],
                           "min_visits": self.gallery.min_visits, "threshold": self.gallery.threshold,
                           "margin": self.gallery.margin, "check": self.check},
            "vision": self.stats(), "cpu_temp_c": cpu_temp(), "uptime_s": round(now - self.started),
            "t": round(now),
        }
        self.publish_json("state", st, retain=True)
        self._dirty = False
        self._last_state = now


def cpu_temp() -> Optional[float]:
    try:
        return round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ main
def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Dog door: camera recognition + paw buttons + MQTT")
    ap.add_argument("--config", default="/etc/petdoor/config.toml")
    ap.add_argument("--mock-controller", action="store_true", help="pretend controller (no serial port)")
    ap.add_argument("--camera-folder", help="read frames from a folder of images instead of the camera")
    ap.add_argument("--no-buttons", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    cfg = Config.load(a.config)
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    rt = Runtime.load(cfg.data_dir / "settings.json", cfg)
    m = cfg["models"]
    mdir = Path(m["dir"])
    detector = vision.Detector(mdir / m["detector"], int(m["threads"]), cfg["vision"]["min_dog_score"])
    embedder = vision.Embedder(mdir / m["embedder"], int(m["threads"]))
    emb_lock = threading.Lock()          # one interpreter, used by the vision thread and by labelling

    gray = bool(cfg["vision"]["match_grayscale"])

    def embed(im: Image.Image):
        # NoIR camera: daylight colours are off and IR night frames are grey, so
        # compare in black and white to make day and night visits look alike.
        if gray:
            im = im.convert("L").convert("RGB")
        with emb_lock:
            return embedder.embed(im)

    def embed_file(p: Path):
        with Image.open(p) as im:
            return embed(im)

    r = cfg["recognizer"]
    gallery = Gallery(cfg.data_dir, embed_file, k=int(r["k"]), threshold=rt.threshold, margin=rt.margin,
                      min_visits=int(r["min_visits"]),
                      cache_name="embeddings-gray.npz" if gray else "embeddings.npz")
    i = cfg["ir"]
    ir = IrLight(None if i["gpio"] in (None, "", -1) else int(i["gpio"]), rt.ir_mode, float(i["lux_on"]),
                 float(i["lux_off"]), float(i["min_switch_s"]))

    c = cfg["camera"]
    if a.camera_folder:
        from .camera import FolderCamera
        cam = FolderCamera(Path(a.camera_folder), fps=min(float(c["fps"]), 5), size=(c["width"], c["height"]))
    else:
        from .camera import PiCamera
        cam = PiCamera((c["width"], c["height"]), float(c["fps"]), bool(c["hflip"]), bool(c["vflip"]))

    from . import controller
    if a.mock_controller:
        port = controller.MockPort()
    else:
        import serial  # pyserial
        port = serial.Serial(cfg["controller"]["port"], int(cfg["controller"]["baud"]), timeout=1)

    vision_loop: Optional[VisionLoop] = None
    from .link import MqttLink
    brain_ref: dict = {}
    link = MqttLink(cfg["mqtt"], on_command=lambda p: brain_ref["b"].put("cmd", p),
                    on_connected=lambda: brain_ref["b"].put("mqtt_up"))
    brain = Brain(cfg, rt, gallery, send=lambda cmd: ctl.send(cmd),
                  publish_json=link.publish_json, publish_bytes=link.publish_bytes,
                  stats=lambda: vision_loop.stats() if vision_loop else {}, ir=ir)
    brain_ref["b"] = brain
    ctl = controller.Link(port, on_state=lambda s: brain.put("ctl_state", s),
                          on_online=lambda on: brain.put("ctl_online", on),
                          on_error=lambda cmd, why: brain.put("ctl_error", cmd, why))
    vision_loop = VisionLoop(cfg, cam, detector, embed, gallery, brain.q, ir)

    keep_buttons = [] if a.no_buttons else __import__("petdoor.buttons", fromlist=["start"]).start(
        cfg["paw"], lambda name: brain.put("paw", name))

    stop = threading.Event()
    link.start()
    ctl.start()
    threading.Thread(target=vision_loop.run, name="vision", daemon=True).start()
    log.info("petdoor %s running (mode %s)", VERSION, rt.mode)
    try:
        brain.run(stop)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        vision_loop.stop()
        ctl.stop()
        link.stop()
        cam.close()
        del keep_buttons


if __name__ == "__main__":
    main()
