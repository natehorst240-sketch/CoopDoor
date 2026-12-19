"""Dog door controller (Pico 2 W). Runs at boot under MicroPython.

Reads lines from the Pi (UART0) and from the USB console, runs door.Door,
and blinks the status LED (slow: running, fast: fault).
"""
import select
import sys
import time

import config as C
from door import Door
from hw import Hardware

hw = Hardware()


def send(line):
    hw.pi_uart.write(line + "\n")
    print(line)


door = Door(hw, C, send)
door.start()

usb = select.poll()
usb.register(sys.stdin, select.POLLIN)
pi_buf = b""
usb_buf = ""
led_at = 0
led_on = False

while True:
    # ---- Pi serial
    n = hw.pi_uart.any()
    if n:
        pi_buf += hw.pi_uart.read(n)
        while b"\n" in pi_buf:
            raw, pi_buf = pi_buf.split(b"\n", 1)
            try:
                door.command(raw.decode().strip())
            except Exception as e:      # never let one bad line stop the loop
                hw.log("command error: %r" % e)
        if len(pi_buf) > 128:
            pi_buf = b""
    # ---- USB console (same commands, plus INFO / SG / JOG)
    while usb.poll(0):
        ch = sys.stdin.read(1)
        if ch in "\r\n":
            if usb_buf.strip():
                try:
                    door.command(usb_buf)
                except Exception as e:
                    hw.log("command error: %r" % e)
            usb_buf = ""
        else:
            usb_buf += ch
    # ---- door
    try:
        door.tick()
    except Exception as e:
        hw.log("tick error: %r" % e)
        door.fault("software")
    # ---- LED
    now = hw.ms()
    if now >= led_at:
        led_on = not led_on
        hw.led(led_on)
        led_at = now + (100 if door.state == "fault" else 500)
    time.sleep_ms(1)
