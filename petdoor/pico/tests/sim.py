"""A simulated carrier board for the door tests: steppers that take real (simulated)
time, leaves that can be blocked, a closed sensor, the lock and the drivers."""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config as REAL  # noqa: E402


def make_cfg(**over):
    c = types.SimpleNamespace(**{k: getattr(REAL, k) for k in dir(REAL) if k.isupper()})
    for k, v in over.items():
        setattr(c, k, v)
    return c


class SimStepper:
    """Behaves like hw.PioStepper: segments run one after another in time;
    a segment is reported done only when all its steps are out."""

    def __init__(self, sim, leaf):
        self.sim, self.leaf = sim, leaf
        self.segs = []           # [count_left, period_us, total]
        self.done = 0
        self.next_step_us = None
        self.positive = True
        self.max_outstanding = 3
        self.periods = []

    def set_dir(self, positive):
        assert not self.segs, "DIR changed while stepping"
        self.positive = positive

    def free_slots(self):
        return self.max_outstanding - len(self.segs)

    def queue(self, count, period_us):
        assert count >= 1 and period_us >= 20
        self.segs.append([count, period_us, count])
        self.periods.append(period_us)
        if self.next_step_us is None:
            self.next_step_us = self.sim.us + period_us

    def run_until(self, us):
        while self.segs and self.next_step_us is not None and self.next_step_us <= us:
            seg = self.segs[0]
            self.leaf.step(+1 if self.positive else -1)
            seg[0] -= 1
            t = self.next_step_us
            if seg[0] == 0:
                self.segs.pop(0)
                self.done += seg[2]
            self.next_step_us = t + self.segs[0][1] if self.segs else None

    def take_done(self):
        n, self.done = self.done, 0
        return n

    def idle(self):
        return not self.segs

    def abort(self):
        self.segs, self.next_step_us = [], None


class Leaf:
    """Physical leaf: angle in microsteps from closed. A block stops it at
    block_at (closing side); the motor then skips and DIAG goes active.
    It cannot go past closed (the frame stop) either."""

    def __init__(self, pos=0):
        self.pos = pos
        self.block_at = None
        self.blocked_since_step = False
        self.enabled = False
        self.skipped = 0

    def step(self, d):
        assert self.enabled, "stepping a disabled driver"
        new = self.pos + d
        if d < 0 and (new < 0 or (self.block_at is not None and new < self.block_at)):
            self.skipped += 1
            self.blocked_since_step = True
            return
        self.blocked_since_step = False
        self.pos = new


class SimDriver:
    def __init__(self):
        self.fail = False
        self.configured = 0

    def configure(self, *a):
        if self.fail:
            raise RuntimeError("no reply")
        self.configured += 1
        return {}

    def was_reset(self):
        return False

    def read(self, reg):
        return 0


class SimHW:
    def __init__(self, cfg, leaf_pos=(0, 0), vin=12.0):
        self.cfg = cfg
        self.us = 0
        self.leaves = [Leaf(leaf_pos[0]), Leaf(leaf_pos[1])]
        self.steppers = [SimStepper(self, self.leaves[i]) for i in (0, 1)]
        self.drivers = [SimDriver(), SimDriver()]
        self.lock_state = False
        self.lock_log = []           # (ms, on)
        self.vin_v = vin
        self.sensor_broken = False
        self.logs = []
        self.stall_diag = True

    # hw interface
    def ms(self):
        return self.us // 1000

    def enable(self, i, on):
        self.leaves[i].enabled = on

    def diag(self, i):
        lf = self.leaves[i]
        active = self.stall_diag and lf.blocked_since_step and not self.steppers[i].idle()
        return self.cfg.DIAG_ACTIVE_LEVEL if active else 1 - self.cfg.DIAG_ACTIVE_LEVEL

    def tmr(self, i):
        closed = self.leaves[i].pos <= 8 and not self.sensor_broken
        lvl = self.cfg.TMR_CLOSED_LEVEL
        return lvl if closed else 1 - lvl

    def lock(self, on):
        if on != self.lock_state:
            self.lock_log.append((self.ms(), on))
        self.lock_state = on

    def vin(self):
        return self.vin_v

    def log(self, msg):
        self.logs.append(msg)

    def advance_ms(self, n=1):
        for _ in range(n):
            self.us += 1000
            for s in self.steppers:
                s.run_until(self.us)


class Rig:
    """Door + simulated hardware + captured output lines."""

    def __init__(self, cfg=None, leaf_pos=(0, 0), start=True, **hwkw):
        import door
        self.cfg = cfg or make_cfg()
        self.hw = SimHW(self.cfg, leaf_pos, **hwkw)
        self.out = []
        self.door = door.Door(self.hw, self.cfg, self.out.append)
        if start:
            self.door.start()

    def run(self, ms, until=None):
        for _ in range(ms):
            self.hw.advance_ms(1)
            self.door.tick()
            if until and until(self):
                return True
        return False

    def cmd(self, line):
        n = len(self.out)
        self.door.command(line)
        return self.out[n:]

    def states(self):
        return [l for l in self.out if l.startswith("STATE")]

    def state(self):
        return self.door.state

    def run_to(self, state, ms=20000, keepalive=True):
        """Run until the door reaches state; the Pi keeps pinging if keepalive."""
        t = 0
        while t < ms:
            if self.run(1000, until=lambda r: r.state() == state):
                return True
            t += 1000
            if keepalive:
                self.door.command("PING")
        return False
