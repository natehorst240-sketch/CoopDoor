"""Settings: config.toml (fixed, edited by hand) plus settings.json in the data
folder (what the dashboard changes: mode, paw buttons, match threshold...)."""
from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "dog_name": "Dog",
    "data_dir": "/var/lib/petdoor",
    "mqtt": {"host": "192.168.68.61", "port": 1883, "user": "", "password": "", "base": "petdoor"},
    "camera": {"source": "pi", "width": 640, "height": 480, "fps": 5, "hflip": False, "vflip": False},
    "models": {"dir": "/opt/petdoor/models", "detector": "efficientdet_lite0.tflite",
               "embedder": "mobilenet_v3_small.tflite", "threads": 4},
    "ir": {"gpio": None, "mode": "auto", "lux_on": 5.0, "lux_off": 60.0, "min_switch_s": 60.0},
    "vision": {"match_grayscale": True, "min_dog_score": 0.45, "min_box_fraction": 0.03, "confirm_frames": 2, "confirm_window_s": 4.0,
               "visit_gap_s": 8.0, "crops_per_visit": 3, "check_every_s": 5.0},
    "recognizer": {"threshold": 0.70, "margin": 0.05, "min_visits": 10, "k": 3},
    "door": {"hold_open_s": 12.0, "manual_hold_s": 60.0, "retry_close_s": 15.0, "max_close_tries": 3},
    "controller": {"port": "/dev/serial0", "baud": 115200},
    "paw": [{"name": "outside", "gpio": 17, "min_press_s": 0.3, "enabled": True}],
}

# What the dashboard may change, with limits.
RUNTIME_LIMITS = {
    "threshold": (0.30, 0.99),
    "margin": (0.0, 0.5),
    "hold_open_s": (3.0, 300.0),
}


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


@dataclass
class Config:
    raw: dict
    path: Path

    @classmethod
    def load(cls, path: str | os.PathLike | None) -> "Config":
        p = Path(path) if path else Path("/etc/petdoor/config.toml")
        over = tomllib.loads(p.read_text()) if p.exists() else {}
        return cls(_merge(DEFAULTS, over), p)

    def __getitem__(self, k: str) -> Any:
        return self.raw[k]

    @property
    def data_dir(self) -> Path:
        return Path(self.raw["data_dir"])


@dataclass
class Runtime:
    """Persisted dashboard choices."""
    path: Path
    mode: str = "auto"
    paw: dict[str, bool] = field(default_factory=dict)
    threshold: float = 0.70
    margin: float = 0.05
    hold_open_s: float = 12.0
    ir_mode: str = "auto"

    @classmethod
    def load(cls, path: Path, cfg: Config) -> "Runtime":
        r = cls(path, threshold=cfg["recognizer"]["threshold"], margin=cfg["recognizer"]["margin"],
                hold_open_s=cfg["door"]["hold_open_s"],
                paw={b["name"]: bool(b.get("enabled", True)) for b in cfg["paw"]})
        try:
            saved = json.loads(Path(path).read_text())
        except (OSError, ValueError):
            saved = {}
        r.ir_mode = cfg["ir"]["mode"]
        if saved.get("mode") in ("auto", "locked", "open"):
            r.mode = saved["mode"]
        if saved.get("ir_mode") in ("auto", "on", "off"):
            r.ir_mode = saved["ir_mode"]
        for name, on in (saved.get("paw") or {}).items():
            if name in r.paw:
                r.paw[name] = bool(on)
        for k in RUNTIME_LIMITS:
            if k in saved:
                try:
                    r.set(k, saved[k])
                except ValueError:
                    pass
        return r

    def set(self, key: str, value: Any) -> None:
        if key not in RUNTIME_LIMITS:
            raise ValueError(f"{key} cannot be changed from the dashboard")
        lo, hi = RUNTIME_LIMITS[key]
        v = float(value)
        if not lo <= v <= hi:
            raise ValueError(f"{key} must be {lo}..{hi}")
        setattr(self, key, v)

    def save(self) -> None:
        data = {"mode": self.mode, "paw": self.paw, "threshold": self.threshold, "margin": self.margin,
                "hold_open_s": self.hold_open_s, "ir_mode": self.ir_mode}
        tmp = Path(self.path).with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(self.path)
