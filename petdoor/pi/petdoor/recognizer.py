"""Is this dog him? A nearest-neighbour check against photos labelled on the
dashboard.

Every dog visit leaves up to a few crops on disk (crops/<event>/<n>.jpg). When a
visit is labelled "him" or "not him" its crops move into gallery/him/<event>/ or
gallery/not_him/<event>/, and their embeddings join the comparison set.

score(e):   s_him = mean of the k best cosine similarities to "him" crops
            s_not = same against "not him" crops (0 if there are none)
            match = s_him >= threshold and s_him - s_not >= margin
Leave-one-visit-out self-test (check()): how many labelled visits of him would
be let in, and how many "not him" visits would be, at the current settings.
"""
from __future__ import annotations

import re
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

import numpy as np

LABELS = ("him", "not_him")
EVENT_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


@dataclass
class Match:
    match: bool
    s_him: float
    s_not: float
    ready: bool


class Gallery:
    def __init__(self, root: Path, embed: Callable[[Path], np.ndarray], k: int = 3,
                 threshold: float = 0.70, margin: float = 0.05, min_visits: int = 10,
                 keep_unlabelled: int = 300, cache_name: str = "embeddings.npz") -> None:
        self.root = Path(root)
        self.embed = embed
        self.k, self.threshold, self.margin, self.min_visits = k, threshold, margin, min_visits
        self.keep_unlabelled = keep_unlabelled
        self._lock = threading.RLock()
        (self.root / "crops").mkdir(parents=True, exist_ok=True)
        for lab in LABELS:
            (self.root / "gallery" / lab).mkdir(parents=True, exist_ok=True)
        self._cache_path = self.root / cache_name
        self._vecs: dict[str, np.ndarray] = {}      # "label/event/n.jpg" -> unit vector
        self._load_cache()
        self.rebuild()

    # ---------------------------------------------------------- storage
    def add_visit(self, event: str, crops: Iterable[bytes]) -> int:
        """Keep a visit's crops (JPEG bytes) so it can be labelled later."""
        _check_event(event)
        d = self.root / "crops" / event
        d.mkdir(parents=True, exist_ok=True)
        n = 0
        for n, jpg in enumerate(crops, 1):
            (d / f"{n}.jpg").write_bytes(jpg)
        self._prune_unlabelled()
        return n

    def label(self, event: str, label: Optional[str]) -> str:
        """label: "him", "not_him", or None to unlabel. Returns where the crops are now."""
        _check_event(event)
        if label is not None and label not in LABELS:
            raise ValueError(f"unknown label {label!r}")
        with self._lock:
            src = self._find(event)
            if src is None:
                raise KeyError(f"no crops kept for event {event} (too old, or no dog crop)")
            dst = (self.root / "crops" / event) if label is None else (self.root / "gallery" / label / event)
            if src != dst:
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.move(str(src), str(dst))
            self.rebuild()
            return "unlabelled" if label is None else label

    def forget(self) -> None:
        """Drop every label (crops go back to unlabelled)."""
        with self._lock:
            for lab in LABELS:
                for ev in list((self.root / "gallery" / lab).iterdir()):
                    dst = self.root / "crops" / ev.name
                    if dst.exists():
                        shutil.rmtree(dst)
                    shutil.move(str(ev), str(dst))
            self.rebuild()

    def _find(self, event: str) -> Optional[Path]:
        for p in [self.root / "crops" / event] + [self.root / "gallery" / lab / event for lab in LABELS]:
            if p.is_dir():
                return p
        return None

    def _prune_unlabelled(self) -> None:
        visits = sorted((p for p in (self.root / "crops").iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
        for p in visits[:-self.keep_unlabelled] if len(visits) > self.keep_unlabelled else []:
            shutil.rmtree(p, ignore_errors=True)

    # ---------------------------------------------------------- vectors
    def _load_cache(self) -> None:
        try:
            z = np.load(self._cache_path)
            self._vecs = {k: z[k] for k in z.files}
        except (OSError, ValueError):
            self._vecs = {}

    def rebuild(self) -> None:
        with self._lock:
            keep: dict[str, np.ndarray] = {}
            self._groups: dict[str, list[tuple[str, np.ndarray]]] = {lab: [] for lab in LABELS}
            for lab in LABELS:
                for ev in sorted((self.root / "gallery" / lab).iterdir()):
                    for f in sorted(ev.glob("*.jpg")):
                        key = f"{lab}/{ev.name}/{f.name}"
                        v = self._vecs.get(key)
                        if v is None:
                            v = _unit(self.embed(f))
                        keep[key] = v
                        self._groups[lab].append((ev.name, v))
            changed = keep.keys() != self._vecs.keys()
            self._vecs = keep
            if changed:
                tmp = self._cache_path.with_suffix(".tmp.npz")
                np.savez(tmp, **keep) if keep else np.savez(tmp)
                tmp.replace(self._cache_path)

    def counts(self) -> dict[str, int]:
        with self._lock:
            return {lab: len({e for e, _ in self._groups[lab]}) for lab in LABELS}

    @property
    def ready(self) -> bool:
        return self.counts()["him"] >= self.min_visits

    # ---------------------------------------------------------- matching
    def _matrix(self, lab: str, skip_event: Optional[str] = None) -> np.ndarray:
        rows = [v for e, v in self._groups[lab] if e != skip_event]
        return np.stack(rows) if rows else np.zeros((0, 1), np.float32)

    def _topk(self, m: np.ndarray, e: np.ndarray) -> float:
        if m.shape[0] == 0:
            return 0.0
        sims = m @ e
        k = min(self.k, sims.size)
        return float(np.mean(np.sort(sims)[-k:]))

    def score(self, e: np.ndarray, skip_event: Optional[str] = None) -> Match:
        e = _unit(e)
        with self._lock:
            s_him = self._topk(self._matrix("him", skip_event), e)
            s_not = self._topk(self._matrix("not_him", skip_event), e)
            ok = s_him >= self.threshold and (s_him - s_not) >= self.margin
            return Match(bool(ok and self.ready), s_him, s_not, self.ready)

    def check(self) -> dict:
        """Leave-one-visit-out: would each labelled visit be let in?"""
        with self._lock:
            out = {}
            for lab in LABELS:
                events = sorted({e for e, _ in self._groups[lab]})
                passed = 0
                for ev in events:
                    vecs = [v for e, v in self._groups[lab] if e == ev]
                    # A visit opens the door if any of its crops matches (like the live check).
                    s = [self.score(v, skip_event=ev) for v in vecs]
                    passed += any(m.s_him >= self.threshold and m.s_him - m.s_not >= self.margin for m in s)
                out[lab] = {"visits": len(events), "let_in": passed}
            return out


def _unit(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def _check_event(event: str) -> None:
    if not EVENT_RE.match(event or ""):
        raise ValueError(f"bad event id {event!r}")

