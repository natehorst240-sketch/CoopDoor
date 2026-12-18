"""Infrared light for the NoIR camera.

A NoIR camera sees in the dark only with an IR illuminator (850 nm LEDs).
With `gpio` set, the Pi switches the illuminator through a MOSFET or relay
module: on when the camera's light estimate (libcamera "Lux") drops below
lux_on, off again above lux_off. The IR light itself raises the estimate, so
lux_off must sit well above what the camera reads with only IR on: watch the
Lux value on the dashboard at night and set it from that.
Illuminator boards with their own light sensor need no GPIO: leave gpio unset.
"""
from __future__ import annotations

from typing import Callable, Optional

IR_MODES = ("auto", "on", "off")


class IrLight:
    def __init__(self, gpio: Optional[int], mode: str = "auto", lux_on: float = 5.0, lux_off: float = 60.0,
                 min_switch_s: float = 60.0, output: Optional[Callable[[bool], None]] = None) -> None:
        if mode not in IR_MODES:
            raise ValueError(f"ir mode must be one of {IR_MODES}")
        if lux_off <= lux_on:
            raise ValueError("ir lux_off must be above lux_on")
        self.mode, self.lux_on, self.lux_off, self.min_switch_s = mode, lux_on, lux_off, min_switch_s
        self.present = gpio is not None or output is not None
        self._out = output
        if self._out is None and gpio is not None:
            from gpiozero import DigitalOutputDevice
            dev = DigitalOutputDevice(int(gpio), initial_value=False)
            self._dev = dev                              # keep a reference: gpiozero releases unreferenced pins
            self._out = lambda on: dev.on() if on else dev.off()
        self.on = False
        self.lux: Optional[float] = None
        self._since = -1e9
        self._set(False, -1e9)

    def _set(self, on: bool, now: float) -> None:
        if self._out:
            self._out(on)
        self.on, self._since = on, now

    def set_mode(self, mode: str, now: float) -> None:
        if mode not in IR_MODES:
            raise ValueError(f"ir mode must be one of {', '.join(IR_MODES)}")
        self.mode = mode
        self._since = -1e9            # apply straight away
        self.update(self.lux, now)

    def update(self, lux: Optional[float], now: float) -> bool:
        self.lux = lux
        want = self.on
        if self.mode == "on":
            want = True
        elif self.mode == "off":
            want = False
        elif lux is not None:
            if not self.on and lux < self.lux_on:
                want = True
            elif self.on and lux > self.lux_off:
                want = False
        if want != self.on and (self.mode != "auto" or now - self._since >= self.min_switch_s):
            self._set(want, now)
        return self.on

    def stats(self) -> dict:
        return {"ir_present": self.present, "ir_mode": self.mode, "ir_on": self.on,
                "lux": None if self.lux is None else round(self.lux, 1)}
