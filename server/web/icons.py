"""Optional custom app icon.

If CUSTOM_ICON (default /app/custom-icon/icon.png, mounted from
server/custom-icon/, git-ignored) exists, the PWA icons are generated from it at
startup; otherwise the bundled icons in static/icons are served.
"""
from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Optional

log = logging.getLogger("coopweb.icons")

# name -> (size, content fraction). Maskable icons keep the image inside the
# central safe zone because launchers crop them to circles or squircles; iOS
# rounds the corners of the apple-touch-icon.
VARIANTS = {
    "icon-192.png": (192, 1.0),
    "icon-512.png": (512, 1.0),
    "icon-maskable-512.png": (512, 0.72),
    "apple-touch-icon.png": (180, 0.86),
}


def build(path: Path) -> Optional[dict[str, bytes]]:
    if not path.is_file():
        return None
    from PIL import Image

    try:
        src = Image.open(path)
        src.load()
    except Exception as e:
        log.warning("custom icon %s unreadable (%s): using bundled icons", path, e)
        return None
    src = src.convert("RGBA")
    # Background for padding: the image's top-left pixel (opaque white if transparent).
    r, g, b, a = src.getpixel((0, 0))
    bg = (r, g, b, 255) if a == 255 else (255, 255, 255, 255)
    # Square the source without cropping.
    side = max(src.size)
    square = Image.new("RGBA", (side, side), bg)
    square.alpha_composite(src, ((side - src.width) // 2, (side - src.height) // 2))

    out = {}
    for name, (size, frac) in VARIANTS.items():
        canvas = Image.new("RGBA", (size, size), bg)
        inner = max(1, round(size * frac))
        canvas.alpha_composite(square.resize((inner, inner), Image.LANCZOS),
                               ((size - inner) // 2, (size - inner) // 2))
        buf = io.BytesIO()
        canvas.convert("RGB").save(buf, "PNG", optimize=True)
        out[name] = buf.getvalue()
    log.info("using custom app icon from %s", path)
    return out
