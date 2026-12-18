"""Frame sources: the Pi camera (picamera2) or a folder of images for testing."""
from __future__ import annotations

import itertools
import time
from pathlib import Path

from PIL import Image


class PiCamera:
    def __init__(self, size=(640, 480), fps: float = 5.0, hflip: bool = False, vflip: bool = False) -> None:
        from libcamera import Transform  # installed with python3-picamera2 (apt)
        from picamera2 import Picamera2

        self.cam = Picamera2()
        cfg = self.cam.create_video_configuration(
            main={"size": tuple(size), "format": "RGB888"},
            transform=Transform(hflip=hflip, vflip=vflip),
            controls={"FrameRate": fps})
        self.cam.configure(cfg)
        self.cam.start()

    lux = None   # libcamera's light estimate for the last frame

    def frame(self) -> Image.Image:
        req = self.cam.capture_request()
        try:
            a = req.make_array("main")
            self.lux = req.get_metadata().get("Lux")
        finally:
            req.release()
        # picamera2's "RGB888" is stored B, G, R in memory: swap to RGB.
        return Image.fromarray(a[:, :, 2::-1].copy())

    def close(self) -> None:
        self.cam.stop()
        self.cam.close()


class FolderCamera:
    """Plays a folder of JPEG/PNG images in a loop (bench testing without a camera)."""

    lux = None

    def __init__(self, folder: Path, fps: float = 2.0, size=(640, 480)) -> None:
        files = sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
        if not files:
            raise SystemExit(f"no images in {folder}")
        self.files = itertools.cycle(files)
        self.period = 1.0 / fps
        self.size = size
        self._next = 0.0

    def frame(self) -> Image.Image:
        wait = self._next - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._next = time.monotonic() + self.period
        with Image.open(next(self.files)) as im:
            return im.convert("RGB").resize(self.size)

    def close(self) -> None:
        pass
