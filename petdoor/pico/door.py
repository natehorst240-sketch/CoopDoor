"""Door logic: commands from the Pi, two leaves, lock, closed sensors, safety.

No MicroPython-only code here: hw is passed in (hw.py on the Pico, a fake in
the tests). See SETUP.md "Controller protocol" for the line protocol.

Positions are in microsteps from closed (positive = open), per leaf.
"""
from motion import Mover

STATES = ("closed", "opening", "open", "closing", "stopped", "obstructed", "fault", "unknown")


class Door:
    def __init__(self, hw, cfg, send):
        self.hw, self.cfg, self.send = hw, cfg, send
        usteps_per_deg = cfg.FULL_STEPS_PER_REV * cfg.MICROSTEPS / 360.0
        self.open_steps = int(cfg.OPEN_DEG * usteps_per_deg)
        self.overtravel = int(cfg.CLOSE_OVERTRAVEL_DEG * usteps_per_deg)
        self.closed_zone = int(cfg.CLOSED_ZONE_DEG * usteps_per_deg)
        self.lock_clear = int(cfg.LOCK_CLEAR_DEG * usteps_per_deg)
        self.lock_zone = int(cfg.LOCK_ZONE_DEG * usteps_per_deg)
        self.seat = max(1, int(cfg.CLOSE_SEAT_DEG * usteps_per_deg))
        self.seating = [False, False]
        self.movers = [Mover(hw.steppers[i], cfg.START_SPS, cfg.ACCEL_SPS2) for i in (0, 1)]
        self.state, self.reason = "unknown", ""
        self._sent = None
        self.phase = None            # what the current job is waiting for
        self.homed = [False, False]
        self.leaf_done = [True, True]
        self.drivers_ok = False
        self.lock_on = False
        self.lock_since = 0
        self.lock_cool_until = 0
        self.diag_count = [0, 0]
        self.move_start = 0
        self.deadline = None
        self.phase_until = 0
        self.last_rx = hw.ms()
        self.wd_tries = 0
        self.wd_retry_at = None
        self.next_driver_try = 0
        self.after_stop = None       # what to do once the leaves have stopped

    # ================================================================ helpers
    def now(self):
        return self.hw.ms()

    def set_state(self, state, reason=""):
        self.state, self.reason = state, reason
        self.report()

    def status_line(self):
        m = self.movers
        s = "STATE %s lock=%d v=%.1f pos=%d,%d" % (self.state, 0 if self.lock_on else 1,
                                                   self.hw.vin(), m[0].pos, m[1].pos)
        if self.reason:
            s += " reason=" + self.reason
        return s

    def report(self, force=False):
        key = (self.state, self.reason)
        if force or key != self._sent:
            self._sent = key
            self.send(self.status_line())

    def tmr_closed(self, i):
        if not self.cfg.TMR_FITTED[i]:
            return None
        return self.hw.tmr(i) == self.cfg.TMR_CLOSED_LEVEL

    def set_lock(self, on):
        now = self.now()
        if on and not self.lock_on:
            if now < self.lock_cool_until:
                return False
            self.lock_since = now
        if not on and self.lock_on and now - self.lock_since > self.cfg.LOCK_MAX_ON_MS // 2:
            self.lock_cool_until = now + self.cfg.LOCK_COOL_MS
        self.lock_on = on
        self.hw.lock(on)
        return True

    def enable(self, on):
        for i in (0, 1):
            self.hw.enable(i, on)

    def stop_all(self):
        for m in self.movers:
            m.stop()

    def idle(self):
        return not any(m.moving() for m in self.movers)

    def setup_drivers(self):
        c = self.cfg
        try:
            for i in (0, 1):
                self.hw.drivers[i].configure(c.RUN_MA, c.HOLD_MA, c.RSENSE_MOHM, c.MICROSTEPS,
                                             c.SHAFT[i], c.SGTHRS)
            self.drivers_ok = True
        except Exception as e:  # TmcError or a UART problem
            self.drivers_ok = False
            self.hw.log("driver setup failed: %s" % e)
        return self.drivers_ok

    def drivers_fresh(self):
        """Re-program a driver that has reset since setup (e.g. a 12 V dip)."""
        try:
            if any(self.hw.drivers[i].was_reset() for i in (0, 1)):
                self.hw.log("driver reset seen: reconfiguring")
                return self.setup_drivers()
            return True
        except Exception as e:
            self.hw.log("driver check failed: %s" % e)
            return self.setup_drivers()

    def fault(self, reason):
        for m in self.movers:
            m.abort()
        self.homed = [False, False]
        self.enable(False)
        self.set_lock(False)
        self.phase, self.deadline, self.after_stop = None, None, None
        self.set_state("fault", reason)

    # ================================================================ start up
    def start(self):
        self.set_lock(False)
        self.enable(False)
        if not self.setup_drivers():
            self.next_driver_try = self.now() + self.cfg.DRIVER_RETRY_S * 1000
            self.set_state("fault", "driver")
            return
        self._initial_position()

    def _initial_position(self):
        if self.tmr_closed(0):
            # Only the left leaf has a sensor; the right is assumed closed with it.
            for m in self.movers:
                m.set_pos(0)
            self.homed = [True, True]
            self.set_state("closed")
        else:
            self.set_state("unknown")

    # ================================================================ commands
    def command(self, line):
        """A line from the Pi (or the USB console). Returns nothing; replies go to send()."""
        self.last_rx = self.now()
        self.wd_tries, self.wd_retry_at = 0, None
        parts = line.strip().split()
        if not parts:
            return
        cmd = parts[0].upper()
        if cmd == "PING":
            self.send("PONG")
        elif cmd == "STATUS":
            self.report(force=True)
        elif cmd == "OPEN":
            err = self.request_open()
            self.send("ERR OPEN " + err if err else "OK OPEN")
        elif cmd == "CLOSE":
            err = self.request_close()
            self.send("ERR CLOSE " + err if err else "OK CLOSE")
        elif cmd == "STOP":
            self.request_stop("command")
            self.send("OK STOP")
        elif cmd in ("INFO", "SG", "JOG"):
            self.console(cmd, parts[1:])
        else:
            self.send("ERR %s unknown_command" % cmd)

    def request_open(self, reason=""):
        if self.state == "fault":
            return "fault"
        if self.hw.vin() < self.cfg.VIN_MIN:
            return "low_voltage"
        if self.state in ("open", "opening"):
            return None
        if not self.homed[0] or not self.homed[1]:
            return "not_homed"          # close once first, to find closed
        self._after_stop(self._begin_open, reason)
        return None

    def request_close(self, reason=""):
        if self.state == "fault":
            if not self.setup_drivers():
                return "fault"
            self.state = "unknown"      # leaves may have moved: home again
        if self.state in ("closed", "closing") and self.phase != "stopping":
            return None
        self._after_stop(self._begin_close, reason)
        return None

    def request_stop(self, reason):
        if self.state in ("closed", "fault"):
            return
        self.stop_all()
        self.after_stop = None
        self.phase, self.deadline = "stopping", None
        self.set_state("stopped", reason)

    def _after_stop(self, then, reason):
        """Run then(reason) once both leaves are standing still."""
        self.stop_all()
        if self.idle():
            then(reason)
        else:
            self.phase = "stopping"
            self.after_stop = (then, reason)

    # ================================================================ jobs
    def _start_moves(self):
        if not self.drivers_fresh():
            self.fault("driver")
            return False
        self.enable(True)
        self.move_start = self.now()
        self.deadline = self.move_start + self.cfg.MOVE_TIMEOUT_S * 1000
        self.diag_count = [0, 0]
        return True

    def _begin_open(self, reason=""):
        if not self._start_moves():
            return
        self.leaf_done = [False, False]
        self.set_lock(True)
        self.phase, self.phase_until = "unlock", self.now() + self.cfg.LOCK_PULL_MS
        self.set_state("opening", reason)

    def _begin_close(self, reason=""):
        if not self._start_moves():
            return
        self.leaf_done = [False, False]
        self.seating = [False, False]
        homing = not (self.homed[0] and self.homed[1])
        for i, m in enumerate(self.movers):
            if homing:
                self.homed[i] = False
                m.set_pos(self.open_steps + self.overtravel)   # assume fully open: worst case
                m.move_to(0 if self.cfg.TMR_FITTED[i] else -self.overtravel, self.cfg.HOME_SPS)
            else:
                m.move_to(0, self.cfg.CLOSE_SPS)
        self.phase = "home" if homing else "close"
        self.set_state("closing", reason or ("homing" if homing else ""))

    def _reopen(self, why):
        """Obstruction while closing: back off to open, keep reporting obstructed."""
        self.set_state("obstructed", why)
        self.stop_all()
        self.phase = "stopping"
        self.after_stop = (self._reopen_go, why)

    def _reopen_go(self, why):
        if not self.homed[0] or not self.homed[1]:
            # position not trusted (homing): stay put rather than guess
            self.phase, self.deadline = None, None
            self.set_state("obstructed", why)
            return
        if not self._start_moves():
            return
        self.leaf_done = [False, False]
        if any(m.pos < self.lock_clear for m in self.movers):
            self.set_lock(True)
        for m in self.movers:
            m.move_to(self.open_steps, self.cfg.OPEN_SPS)
        self.phase = "reopen"

    # ================================================================ tick
    def tick(self):
        now = self.now()
        for m in self.movers:
            m.service()
        self._lock_guard(now)

        if self.state == "fault":
            if not self.drivers_ok and self.reason == "driver" and now >= self.next_driver_try:
                self.next_driver_try = now + self.cfg.DRIVER_RETRY_S * 1000
                if self.setup_drivers():
                    self._initial_position()
            return

        if self.deadline is not None and now > self.deadline and not self.idle():
            self.fault("timeout")
            return

        ph = self.phase
        if ph == "stopping":
            if self.idle():
                self.phase, self.deadline = None, None
                if self.after_stop:
                    then, reason = self.after_stop
                    self.after_stop = None
                    then(reason)
                elif self.state == "stopped":
                    self.enable(True)          # hold where it stopped
        elif ph == "unlock":
            if now >= self.phase_until:
                for m in self.movers:
                    m.move_to(self.open_steps, self.cfg.OPEN_SPS)
                self.phase = "open"
        elif ph in ("open", "reopen"):
            self._tick_opening(now)
        elif ph in ("close", "home", "overtravel"):
            self._tick_closing(now)
        elif ph == "settle":
            if now >= self.phase_until:
                self.set_lock(False)
                self.phase, self.phase_until = "rest", now + 150
        elif ph == "rest":
            if now >= self.phase_until:
                self.enable(False)
                self.phase = None

        self._watchdog(now)

    def _stalled(self, i, now):
        c = self.cfg
        if not c.STALL_DETECT or not self.movers[i].moving():
            self.diag_count[i] = 0
            return False
        if now - self.move_start < c.STALL_BLANK_MS or self.movers[i].speed() < c.STALL_MIN_SPS:
            self.diag_count[i] = 0
            return False
        if self.hw.diag(i) == c.DIAG_ACTIVE_LEVEL:
            self.diag_count[i] += 1
        else:
            self.diag_count[i] = 0
        return self.diag_count[i] >= c.STALL_FILTER

    def _driver_error(self):
        try:
            return any(self.hw.drivers[i].read(0x01) & 0x2 for i in (0, 1))   # GSTAT drv_err
        except Exception:
            return False

    def _tick_opening(self, now):
        for i, m in enumerate(self.movers):
            if self._stalled(i, now):
                if self._driver_error():
                    self.fault("driver_error")
                    return
                self.request_stop("stall_opening")
                return
        if self.lock_on and all(m.pos >= self.lock_clear for m in self.movers):
            self.set_lock(False)
        if self.idle():
            reopened = self.phase == "reopen"
            self.set_lock(False)
            self.phase, self.deadline = None, None
            self.set_state("open", "reopened" if reopened else "")

    def _tick_closing(self, now):
        c = self.cfg
        homing = self.phase == "home"
        for i, m in enumerate(self.movers):
            if self.leaf_done[i]:
                continue
            sensor = self.tmr_closed(i)
            if sensor or self.seating[i]:
                # Sensor says closed: go on slowly a little further so the leaf
                # seats against the frame (the motor just skips there), then call it 0.
                if not self.seating[i]:
                    self.seating[i] = True
                    m.move_to(m.planned - self.seat, c.START_SPS)
                elif not m.moving():
                    m.set_pos(0)
                    self.homed[i] = True
                    self.leaf_done[i] = True
                continue
            if self._stalled(i, now):
                if self._driver_error():
                    self.fault("driver_error")
                    return
                if sensor is None and (homing or m.pos <= self.closed_zone):
                    m.stop()                             # no-sensor leaf hit its stop
                    self.leaf_done[i] = None             # set_pos once it is idle
                    continue
                self._reopen("stall")
                return
            if self.leaf_done[i] is None and not m.moving():
                m.set_pos(0)
                self.homed[i] = True
                self.leaf_done[i] = True
                continue
            if not m.moving():
                if sensor is None:
                    # No sensor: at the end of a normal close the count says 0;
                    # at the end of homing it has been driven into its stop.
                    m.set_pos(0)
                    self.homed[i] = True
                    self.leaf_done[i] = True
                elif m.pos > -self.overtravel:           # creep on, looking for the sensor
                    m.move_to(-self.overtravel, c.START_SPS)
                else:
                    self._reopen("no_sensor")            # leaf did not reach the sensor
                    return
            if self.lock_zone and not self.lock_on and max(mm.pos for mm in self.movers) <= self.lock_zone:
                self.set_lock(True)                      # pull the pin for the last part
        if all(self.leaf_done):
            self.stop_all()
            if self.idle():
                self.deadline = None
                self.phase, self.phase_until = "settle", now + c.LOCK_SETTLE_MS
                self.set_state("closed")

    def _lock_guard(self, now):
        if self.lock_on and now - self.lock_since > self.cfg.LOCK_MAX_ON_MS:
            self.hw.log("lock on too long: released")
            self.set_lock(False)

    def _watchdog(self, now):
        c = self.cfg
        if now - self.last_rx < c.WATCHDOG_S * 1000:
            return
        if self.state in ("closed", "closing", "fault") or self.phase is not None:
            return
        if self.state == "obstructed" or (self.state == "open" and self.reason == "reopened"):
            if self.wd_tries >= c.MAX_CLOSE_TRIES:
                return
            if self.wd_retry_at is None:
                self.wd_retry_at = now + c.RETRY_CLOSE_S * 1000
                return
            if now < self.wd_retry_at:
                return
        self.wd_tries += 1
        self.wd_retry_at = None
        self.hw.log("no word from the Pi for %d s: closing" % c.WATCHDOG_S)
        self.request_close("watchdog")

    # ================================================================ console
    def console(self, cmd, args):
        """Commissioning commands, meant for the USB console."""
        hw = self.hw
        if cmd == "INFO":
            for i in (0, 1):
                d = hw.drivers[i]
                try:
                    self.send("INFO %s ioin=0x%08x gstat=0x%x drv_status=0x%08x sg=%d diag=%d tmr=%s" % (
                        "LR"[i], d.read(0x06), d.read(0x01), d.read(0x6F), d.read(0x41) & 0x3FF,
                        hw.diag(i), hw.tmr(i)))
                except Exception as e:
                    self.send("INFO %s error %s" % ("LR"[i], e))
            self.report(force=True)
        elif cmd == "SG":
            # SG_RESULT now (read it while a leaf moves freely, then while you hold it)
            try:
                self.send("SG %d %d" % (hw.drivers[0].read(0x41) & 0x3FF, hw.drivers[1].read(0x41) & 0x3FF))
            except Exception as e:
                self.send("ERR SG %s" % e)
        elif cmd == "JOG":
            # JOG L|R <usteps>: move one leaf, no safety logic. Only when stopped/unknown.
            if self.state not in ("stopped", "unknown", "open") or len(args) != 2 or args[0].upper() not in "LR":
                self.send("ERR JOG usage: JOG L|R <steps>, door stopped/unknown/open")
                return
            i = "LR".index(args[0].upper())
            m = self.movers[i]
            if m.moving() or not self._start_moves():
                self.send("ERR JOG busy")
                return
            self.deadline = None
            m.move_to(m.pos + int(args[1]), self.cfg.HOME_SPS)
            self.homed = [False, False]       # a jog loses the reference
            self.phase = "stopping"
            self.set_state("stopped", "jog")
            self.send("OK JOG")
