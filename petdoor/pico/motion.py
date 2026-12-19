"""Trapezoid moves for one leaf, fed to a step generator in short segments.

The stepper object (hw.PioStepper on the Pico, a fake in the tests) needs:
    set_dir(positive)          DIR level for "towards open" (True) or "towards closed"
    free_slots()               how many more segments it will take now
    queue(count, period_us)    emit count steps, period_us apart
    take_done()                steps finished since the last call
    idle()                     nothing queued or running
    abort()                    stop now and drop anything queued
Steps are only counted once the generator reports them done, so pos is the
leaf's real position (in steps from closed, positive = open) as long as the
motor has not skipped.
"""

SEGMENT_S = 0.012       # aim for ~12 ms of steps per segment
MIN_PERIOD_US = 60      # step generator limit, with margin


class Mover:
    def __init__(self, stepper, start_sps, accel_sps2):
        self.st = stepper
        self.start_sps, self.accel = float(start_sps), float(accel_sps2)
        self.pos = 0            # steps done, from closed
        self.planned = 0        # pos plus steps queued but not yet done
        self.target = None
        self.dir = 0
        self.v = 0.0
        self.vmax = 0.0

    # -------------------------------------------------------------- control
    def move_to(self, target, vmax_sps):
        """Start (or retarget) a move. Reversing while moving is only allowed
        once the queue has drained: call stop() and wait for idle() first."""
        target = int(target)
        d = 1 if target > self.planned else -1 if target < self.planned else 0
        if d and self.dir and d != self.dir and not self.st.idle():
            raise ValueError("reverse while moving")
        self.target, self.vmax = target, float(vmax_sps)
        if d and d != self.dir:
            self.dir = d
            self.st.set_dir(d > 0)
            self.v = 0.0
        if not d:
            self.target = None

    def stop(self):
        """Queue nothing more; what is queued (a few ms) still runs."""
        self.target = None

    def abort(self):
        """Stop the step generator at once (faults only): steps already
        queued are dropped, so the position is no longer trusted."""
        self.st.abort()
        self.target = None
        self.planned = self.pos
        self.v, self.dir = 0.0, 0

    def set_pos(self, pos):
        """Re-reference (the closed sensor or a stop says where the leaf is)."""
        if not self.st.idle():
            raise ValueError("set_pos while moving")
        self.pos = self.planned = int(pos)

    def moving(self):
        return self.target is not None or not self.st.idle()

    # -------------------------------------------------------------- service
    def service(self):
        """Call often (every few ms). Returns steps done since the last call."""
        n = self.st.take_done()
        if n:
            self.pos += self.dir * n
        if self.target is None:
            if self.st.idle():
                self.v = 0.0
                self.dir = 0 if self.planned == self.pos else self.dir
            return n
        while self.st.free_slots() > 0 and self.target is not None:
            remaining = (self.target - self.planned) * self.dir
            if remaining <= 0:
                self.target = None
                break
            v = self.v if self.v > 0 else self.start_sps
            # speed at the end of this segment: accelerate, but stay able to stop in time
            v_acc = min(self.vmax, (v * v + 2 * self.accel * v * SEGMENT_S) ** 0.5)
            v_dec = (2 * self.accel * remaining) ** 0.5
            v = max(self.start_sps, min(v_acc, v_dec))
            count = max(1, min(remaining, int(v * SEGMENT_S)))
            period = max(MIN_PERIOD_US, int(1000000 / v))
            self.st.queue(count, period)
            self.planned += self.dir * count
            self.v = v
        return n

    def speed(self):
        return self.v if not self.st.idle() else 0.0
