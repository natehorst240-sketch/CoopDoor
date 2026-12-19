"""Paw buttons: momentary switches from a GPIO pin to GND (internal pull-up).
A press counts once it has been held for min_press_s, which filters out
bounces and a brush in passing."""
from __future__ import annotations

from typing import Callable


def start(buttons: list[dict], on_press: Callable[[str], None]) -> list:
    from gpiozero import Button  # Raspberry Pi OS: python3-gpiozero (apt)

    keep = []
    for b in buttons:
        btn = Button(int(b["gpio"]), pull_up=True, bounce_time=0.03, hold_time=float(b.get("min_press_s", 0.3)))
        name = b["name"]
        btn.when_held = lambda _btn=None, n=name: on_press(n)
        keep.append(btn)  # gpiozero stops watching a pin when its Button is garbage-collected
    return keep
