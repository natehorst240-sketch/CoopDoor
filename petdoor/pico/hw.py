"""Pico 2 W hardware for door.py (MicroPython, rp2 port). Not importable on a PC.

STEP pulses come from one PIO state machine per leaf, so step timing does not
depend on the Python loop. Python queues (count, period) segments; the state
machine pushes one word back when a segment is done, which is how steps are
counted.
"""
import time

import rp2
from machine import ADC, Pin, UART

import config as C
from tmc2209 import Driver

SM_FREQ = 1_000_000          # 1 tick = 1 us
PIO_OVERHEAD_US = 12         # cycles per step outside the delay loop (see step_prog)


@rp2.asm_pio(set_init=rp2.PIO.OUT_LOW)
def step_prog():
    # word 1: steps-1, word 2: delay; one STEP pulse (8 us high) per step
    wrap_target()
    pull(block)
    mov(x, osr)
    pull(block)
    label("step")
    set(pins, 1)[7]
    set(pins, 0)
    mov(y, osr)
    label("wait")
    jmp(y_dec, "wait")
    jmp(x_dec, "step")
    push(noblock)            # one word per finished segment
    wrap()


class PioStepper:
    """Up to 3 segments outstanding: 2 waiting in the TX FIFO (4 words) and
    1 running, so the 4-word RX FIFO can never overflow."""

    MAX_OUTSTANDING = 3

    def __init__(self, sm_id, step_pin, dir_pin):
        self.step_pin = step_pin
        self.dir = Pin(dir_pin, Pin.OUT, value=0)
        self.sm_id = sm_id
        self.sm = None
        self.pending = []        # counts of segments not yet reported done
        self._start()

    def _start(self):
        self.sm = rp2.StateMachine(self.sm_id, step_prog, freq=SM_FREQ, set_base=Pin(self.step_pin))
        self.sm.active(1)

    def set_dir(self, positive):
        self.dir.value(1 if positive else 0)
        time.sleep_us(5)         # DIR setup time before the next STEP

    def free_slots(self):
        return self.MAX_OUTSTANDING - len(self.pending)

    def queue(self, count, period_us):
        delay = max(1, int(period_us) - PIO_OVERHEAD_US)
        self.sm.put(count - 1)
        self.sm.put(delay)
        self.pending.append(count)

    def take_done(self):
        n = 0
        while self.sm.rx_fifo() and self.pending:
            self.sm.get()
            n += self.pending.pop(0)
        return n

    def idle(self):
        return not self.pending

    def abort(self):
        self.sm.active(0)
        while self.sm.tx_fifo():           # empty both FIFOs before starting again
            self.sm.exec("pull(noblock)")
        while self.sm.rx_fifo():
            self.sm.get()
        self.pending = []
        self._start()                      # fresh state machine (STEP pin low)


class Hardware:
    def __init__(self):
        self.steppers = [PioStepper(i, C.PIN_STEP[i], C.PIN_DIR[i]) for i in (0, 1)]
        self._en = [Pin(p, Pin.OUT, value=1) for p in C.PIN_EN_N]      # 1 = disabled
        self._diag = [Pin(p, Pin.IN) for p in C.PIN_DIAG]
        self._tmr = [Pin(p, Pin.IN) for p in C.PIN_TMR]                 # pulled up on the board
        self._lock = Pin(C.PIN_LOCK, Pin.OUT, value=0)
        self._led = Pin(C.PIN_LED, Pin.OUT, value=0)
        self._adc = ADC(Pin(C.PIN_VIN_ADC))
        self.tmc_uart = UART(1, C.TMC_BAUD, tx=Pin(C.PIN_TMC_TX), rx=Pin(C.PIN_TMC_RX))
        self.pi_uart = UART(0, C.PI_BAUD, tx=Pin(C.PIN_PI_TX), rx=Pin(C.PIN_PI_RX))
        self.drivers = [Driver(self.tmc_uart, C.TMC_ADDR[i], time.sleep_ms) for i in (0, 1)]
        self._t0 = time.ticks_ms()
        self._ms = 0

    def ms(self):
        # ticks_ms wraps; keep our own running count
        t = time.ticks_ms()
        self._ms += time.ticks_diff(t, self._t0)
        self._t0 = t
        return self._ms

    def enable(self, i, on):
        self._en[i].value(0 if on else 1)

    def diag(self, i):
        return self._diag[i].value()

    def tmr(self, i):
        return self._tmr[i].value()

    def lock(self, on):
        self._lock.value(1 if on else 0)

    def led(self, on):
        self._led.value(1 if on else 0)

    def vin(self):
        return self._adc.read_u16() * C.VIN_SCALE

    def log(self, msg):
        print("# " + msg)
