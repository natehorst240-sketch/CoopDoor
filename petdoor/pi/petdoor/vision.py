"""Camera frame -> "is there a dog, and is it him?".

Detector: EfficientDet-Lite0 (COCO, int8, with built-in box decoding and NMS),
from the TensorFlow Lite Raspberry Pi example. Embedder: MobileNetV3-small
image embedder from MediaPipe (1024-d feature vector, input 224x224 RGB 0..1).
fetch_models.sh downloads both and checks their SHA-256.
"""
from __future__ import annotations

import io
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw


def _interpreter(path: Path, threads: int):
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:  # older installs
        from tflite_runtime.interpreter import Interpreter  # type: ignore
    it = Interpreter(model_path=str(path), num_threads=threads)
    it.allocate_tensors()
    return it


@dataclass
class Box:
    score: float
    x0: float     # normalised 0..1, in the frame given to detect()
    y0: float
    x1: float
    y1: float

    @property
    def area(self) -> float:
        return max(0.0, self.x1 - self.x0) * max(0.0, self.y1 - self.y0)


class Detector:
    def __init__(self, model: Path, threads: int = 4, min_score: float = 0.45) -> None:
        self.it = _interpreter(model, threads)
        self.min_score = min_score
        inp = self.it.get_input_details()[0]
        self.inp = inp["index"]
        self.size = (int(inp["shape"][2]), int(inp["shape"][1]))
        labels = zipfile.ZipFile(model).read("labelmap.txt").decode().splitlines()
        self.dog = labels.index("dog")
        self._map_outputs()

    def _map_outputs(self) -> None:
        """Boxes [N,4], classes [N], scores [N], count [1]: told apart by shape and
        by running once on a blank image (scores are 0..1, classes are integers)."""
        outs = self.it.get_output_details()
        boxes = [o for o in outs if len(o["shape"]) == 3]
        count = [o for o in outs if len(o["shape"]) == 1]
        flat = [o for o in outs if len(o["shape"]) == 2]
        if len(boxes) != 1 or len(count) != 1 or len(flat) != 2:
            raise RuntimeError("unexpected detector outputs: use the model from fetch_models.sh")
        self.boxes_i, self.count_i = boxes[0]["index"], count[0]["index"]
        # By name the TF example model has :1 = scores, :2 = classes; check rather than trust.
        by_name = sorted(flat, key=lambda o: o["name"])
        self.scores_i, self.classes_i = by_name[0]["index"], by_name[1]["index"]
        self.it.set_tensor(self.inp, np.full((1, self.size[1], self.size[0], 3), 127, np.uint8))
        self.it.invoke()
        a, b = self.it.get_tensor(self.scores_i)[0], self.it.get_tensor(self.classes_i)[0]
        if np.any(a > 1.0) and np.all(b <= 1.0):
            self.scores_i, self.classes_i = self.classes_i, self.scores_i

    def detect(self, rgb: Image.Image) -> list[Box]:
        x = np.asarray(rgb.resize(self.size, Image.BILINEAR), np.uint8)[None]
        self.it.set_tensor(self.inp, x)
        self.it.invoke()
        boxes = self.it.get_tensor(self.boxes_i)[0]
        classes = self.it.get_tensor(self.classes_i)[0]
        scores = self.it.get_tensor(self.scores_i)[0]
        n = int(self.it.get_tensor(self.count_i).reshape(-1)[0])
        out = []
        for i in range(min(n, len(scores))):
            if int(classes[i]) == self.dog and scores[i] >= self.min_score:
                y0, x0, y1, x1 = (float(np.clip(v, 0, 1)) for v in boxes[i])
                out.append(Box(float(scores[i]), x0, y0, x1, y1))
        return sorted(out, key=lambda b: b.area * b.score, reverse=True)


class Embedder:
    def __init__(self, model: Path, threads: int = 4) -> None:
        self.it = _interpreter(model, threads)
        inp = self.it.get_input_details()[0]
        self.inp = inp["index"]
        self.size = (int(inp["shape"][2]), int(inp["shape"][1]))
        self.out = self.it.get_output_details()[0]["index"]

    def embed(self, rgb: Image.Image) -> np.ndarray:
        x = np.asarray(rgb.convert("RGB").resize(self.size, Image.BILINEAR), np.float32)[None] / 255.0
        self.it.set_tensor(self.inp, x)
        self.it.invoke()
        v = self.it.get_tensor(self.out).reshape(-1).astype(np.float32)
        n = float(np.linalg.norm(v))
        return v / n if n > 0 else v

    def embed_file(self, path: Path) -> np.ndarray:
        with Image.open(path) as im:
            return self.embed(im)


class Motion:
    """Cheap change detector on a tiny greyscale copy, so the detector only runs
    when something moves (or while a dog visit is in progress)."""

    def __init__(self, threshold: int = 25, min_fraction: float = 0.01) -> None:
        self.threshold, self.min_fraction = threshold, min_fraction
        self.bg: Optional[np.ndarray] = None

    def moved(self, rgb: Image.Image) -> bool:
        g = np.asarray(rgb.convert("L").resize((80, 60), Image.BILINEAR), np.float32)
        if self.bg is None:
            self.bg = g
            return True
        diff = np.abs(g - self.bg) > self.threshold
        self.bg = 0.9 * self.bg + 0.1 * g     # follows slow light changes
        return float(diff.mean()) >= self.min_fraction


def crop(rgb: Image.Image, b: Box, margin: float = 0.12) -> Image.Image:
    W, H = rgb.size
    w, h = b.x1 - b.x0, b.y1 - b.y0
    side = max(w * W, h * H) * (1 + 2 * margin)          # square crop around the dog
    cx, cy = (b.x0 + b.x1) / 2 * W, (b.y0 + b.y1) / 2 * H
    box = (int(cx - side / 2), int(cy - side / 2), int(cx + side / 2), int(cy + side / 2))
    return rgb.crop(box).resize((224, 224), Image.BILINEAR)   # out-of-frame parts are black


def jpeg(im: Image.Image, quality: int = 75) -> bytes:
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def annotate(rgb: Image.Image, b: Optional[Box], text: str, color=(255, 210, 0)) -> Image.Image:
    im = rgb.copy()
    d = ImageDraw.Draw(im)
    W, H = im.size
    if b:
        d.rectangle([b.x0 * W, b.y0 * H, b.x1 * W, b.y1 * H], outline=color, width=3)
    d.rectangle([0, H - 22, W, H], fill=(0, 0, 0))
    d.text((6, H - 18), text, fill=color)
    return im


class Timer:
    def __init__(self) -> None:
        self.ms: dict[str, float] = {}

    def __call__(self, name: str):
        t = self
        class _T:
            def __enter__(self):
                self.t0 = time.perf_counter()
            def __exit__(self, *a):
                ms = (time.perf_counter() - self.t0) * 1000
                t.ms[name] = round(0.8 * t.ms.get(name, ms) + 0.2 * ms, 1)
        return _T()
