import io

from fastapi.testclient import TestClient
from PIL import Image

import app as coopweb
import icons
from conftest import FakeBridge, make_settings


def test_custom_icon_generates_all_sizes(tmp_path):
    src = tmp_path / "icon.png"
    Image.new("RGB", (300, 200), (200, 30, 30)).save(src)  # non-square on purpose
    out = icons.build(src)
    for name, (size, _) in icons.VARIANTS.items():
        im = Image.open(io.BytesIO(out[name]))
        assert im.size == (size, size), name
    # Maskable variant is padded with the background (top-left pixel) colour.
    m = Image.open(io.BytesIO(out["icon-maskable-512.png"])).convert("RGB")
    assert m.getpixel((2, 2)) == (200, 30, 30)


def test_missing_or_broken_icon_falls_back(tmp_path):
    assert icons.build(tmp_path / "nope.png") is None
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    assert icons.build(bad) is None


def test_served_icon_is_custom_when_present(tmp_path):
    src = tmp_path / "icon.png"
    Image.new("RGB", (64, 64), (0, 0, 255)).save(src)
    with TestClient(coopweb.create_app(make_settings(custom_icon=str(src)), FakeBridge)) as c:
        r = c.get("/icons/icon-192.png")  # public: no login needed
        assert r.status_code == 200
        assert Image.open(io.BytesIO(r.content)).convert("RGB").getpixel((96, 96)) == (0, 0, 255)
        assert c.get("/icons/other.png", follow_redirects=False).status_code == 303  # not public
    with TestClient(coopweb.create_app(make_settings(custom_icon=str(tmp_path / "none.png")), FakeBridge)) as c:
        assert c.get("/icons/icon-maskable-512.png").status_code == 200  # bundled
