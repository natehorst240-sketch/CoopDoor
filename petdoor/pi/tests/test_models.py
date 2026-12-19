"""Runs the real models when they are present (PETDOOR_MODELS=<dir with both .tflite files>)
and test images in PETDOOR_TEST_IMAGES (dog.jpg = a dog, other.jpg = no dog)."""
import os
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageOps

MODELS = Path(os.environ.get("PETDOOR_MODELS", "/opt/petdoor/models"))
IMAGES = Path(os.environ.get("PETDOOR_TEST_IMAGES", "/nonexistent"))
pytestmark = pytest.mark.skipif(
    not (MODELS / "efficientdet_lite0.tflite").exists() or not (IMAGES / "dog.jpg").exists(),
    reason="models or test images not available")


def test_detect_crop_embed():
    from petdoor import vision
    det = vision.Detector(MODELS / "efficientdet_lite0.tflite")
    emb = vision.Embedder(MODELS / "mobilenet_v3_small.tflite")
    dog = Image.open(IMAGES / "dog.jpg").convert("RGB")
    boxes = det.detect(dog)
    assert boxes and boxes[0].score > 0.6 and boxes[0].area > 0.3
    assert det.detect(Image.open(IMAGES / "other.jpg").convert("RGB")) == []
    c = vision.crop(dog, boxes[0])
    assert c.size == (224, 224)
    a, b = emb.embed(c), emb.embed(ImageOps.mirror(c))
    assert abs(np.linalg.norm(a) - 1) < 1e-4 and float(a @ b) > 0.85
    assert float(a @ emb.embed(Image.open(IMAGES / "other.jpg"))) < 0.3
