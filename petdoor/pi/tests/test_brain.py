"""Whole decision path with fakes: vision loop -> brain -> controller commands and MQTT messages."""
import numpy as np
from PIL import Image

from petdoor import main as pm
from petdoor.config import Config, Runtime
from petdoor.recognizer import Gallery
from petdoor.vision import Box


class FakeDet:
    def __init__(self):
        self.boxes = []

    def detect(self, frame):
        return list(self.boxes)


def make(tmp_path, him=(1.0, 0.0)):
    cfg = Config.load(tmp_path / "none.toml")
    cfg.raw["data_dir"] = str(tmp_path)
    cfg.raw["recognizer"]["min_visits"] = 1
    rt = Runtime.load(tmp_path / "settings.json", cfg)
    emb = {"v": np.array(him, np.float32)}
    gal = Gallery(tmp_path, lambda p: np.array([1.0, 0.0], np.float32), min_visits=1)
    sent, msgs, blobs = [], [], []
    brain = pm.Brain(cfg, rt, gal, send=lambda c: sent.append(c) or True,
                     publish_json=lambda sub, o, retain=False: msgs.append((sub, o)),
                     publish_bytes=lambda sub, b: blobs.append(sub))
    brain.policy.controller_online = True
    brain.policy.door = "closed"
    det = FakeDet()
    loop = pm.VisionLoop(cfg, None, det, lambda im: emb["v"], gal, brain.q)
    return brain, loop, det, emb, gal, sent, msgs, blobs


def drain(brain, now):
    while not brain.q.empty():
        brain.handle(brain.q.get(), now)


def frame():
    return Image.new("RGB", (64, 48), (90, 90, 90))


def test_untrained_visit_is_logged_and_labelled_then_recognised(tmp_path):
    brain, loop, det, emb, gal, sent, msgs, blobs = make(tmp_path)
    det.boxes = [Box(0.9, 0.2, 0.2, 0.8, 0.9)]
    for t in range(3):
        loop.step(frame(), 100 + t)
    det.boxes = []
    loop.step(frame(), 120)                         # gap > visit_gap_s: visit ends
    drain(brain, 120)
    ev = [o for s, o in msgs if s == "event"][-1]
    assert ev["kind"] == "dog" and "not trained" in ev["decision"] and ev["labelable"] and ev["image"]
    assert sent == []
    brain.command({"id": "c1", "label": {"event": ev["id"], "as": "him"}}, 121)
    assert ("ack", {"id": "c1", "ok": True, "detail": f"{ev['id']} him"}) in msgs
    assert gal.ready

    det.boxes = [Box(0.9, 0.2, 0.2, 0.8, 0.9)]
    loop.step(frame(), 200)
    loop.step(frame(), 201)                          # second matching frame confirms
    drain(brain, 201)
    assert sent == ["OPEN"]
    ev = [o for s, o in msgs if s == "event"][-1]
    assert ev["kind"] == "recognized" and ev["decision"] == "opened"
    assert f"event/{ev['id']}/jpg" in blobs


def test_commands_mode_paw_settings_and_stale_door(tmp_path):
    brain, *_rest, sent, msgs, _ = make(tmp_path)
    brain.command({"id": "a", "mode": "locked"}, 1.8e9)
    assert sent == ["CLOSE"] and brain.rt.mode == "locked"
    assert Runtime.load(tmp_path / "settings.json", brain.cfg).mode == "locked"
    brain.command({"id": "b", "paw": {"outside": False}}, 1.8e9)
    assert brain.policy.paw_enabled == {"outside": False}
    brain.command({"id": "c", "settings": {"threshold": 2}}, 1.8e9)
    assert ("ack", {"id": "c", "ok": False, "detail": "threshold must be 0.3..0.99"}) in msgs
    brain.command({"id": "d", "door": "open", "at": 1.8e9 - 300}, 1.8e9)
    assert msgs[-1] == ("ack", {"id": "d", "ok": False, "detail": "command too old, not run"})
    brain.command({"id": "e", "door": "open", "at": 1.8e9 - 2}, 1.8e9)
    assert sent[-1] == "OPEN"
    from petdoor.ir import IrLight
    assert ("ack", {"id": "f", "ok": False, "detail": "no IR light wired (set [ir] gpio in config.toml)"}) == (
        brain.command({"id": "f", "ir": "on"}, 1.8e9) or msgs[-1])
    brain.ir = IrLight(None, output=lambda on: None)
    brain.command({"id": "g", "ir": "on"}, 1.8e9)
    assert msgs[-1] == ("ack", {"id": "g", "ok": True, "detail": "IR light on"}) and brain.rt.ir_mode == "on"
    brain.publish_state(1.8e9)
    st = [o for s, o in msgs if s == "state"][-1]
    assert st["mode"] == "locked" and st["paw"] == {"outside": False} and st["recognizer"]["him"] == 0


def test_manual_close_in_open_mode_is_saved(tmp_path):
    brain, *_ , sent, msgs, blobs = make(tmp_path)
    brain.command({"id": "m1", "mode": "open"}, 100)
    assert brain.rt.mode == "open"
    brain.command({"id": "c1", "door": "close", "at": 101}, 101)
    assert brain.policy.mode == "auto" and brain.rt.mode == "auto"
    import json
    assert json.loads((tmp_path / "settings.json").read_text())["mode"] == "auto"


def test_restart_with_door_open_in_auto_closes_after_hold(tmp_path):
    brain, *_ , sent, msgs, blobs = make(tmp_path)
    brain.policy.link(False)
    brain.policy.link(True)                         # as after a restart: no door state seen yet
    brain.handle(("ctl_state", {"door": "open"}), 100)
    assert sent == []
    brain.apply(brain.policy.tick(100 + brain.policy.hold_open_s), 100 + brain.policy.hold_open_s)
    assert sent == ["CLOSE"]
