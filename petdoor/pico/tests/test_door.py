import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sim import Rig, make_cfg  # noqa: E402


def opened(r):
    assert r.cmd("OPEN") == ["OK OPEN"] or r.out[-1] == "OK OPEN"
    assert r.run_to("open"), r.states()
    return r


def test_boot_closed_then_open_and_close():
    r = Rig()
    assert r.state() == "closed"
    assert r.states()[-1].startswith("STATE closed lock=1")
    out = r.cmd("OPEN")
    assert out[-1] == "OK OPEN" and r.state() == "opening"
    assert r.hw.lock_state                                 # pin pulled before any step
    assert all(l.pos == 0 for l in r.hw.leaves)
    r.run(r.cfg.LOCK_PULL_MS - 5)
    assert all(l.pos == 0 for l in r.hw.leaves)
    assert r.run_to("open")
    assert not r.hw.lock_state                             # released once clear
    assert [l.pos for l in r.hw.leaves] == [r.door.open_steps] * 2
    assert all(l.enabled for l in r.hw.leaves)             # holding open

    assert r.cmd("CLOSE")[-1] == "OK CLOSE"
    assert r.run_to("closed")
    assert r.hw.lock_state                                 # pulled for the last part of the swing
    r.run(500)
    assert not r.hw.lock_state                             # then dropped in
    assert not any(l.enabled for l in r.hw.leaves)         # drivers off at rest
    assert [l.pos for l in r.hw.leaves] == [0, 0]
    seq = [s.split()[1] for s in r.states()]
    assert seq == ["closed", "opening", "open", "closing", "closed"]


def test_lock_is_never_on_too_long():
    r = Rig()
    for _ in range(3):
        opened(r)
        r.cmd("CLOSE")
        assert r.run_to("closed")
        r.run(1000)
    on_at = None
    for t, on in r.hw.lock_log:
        if on:
            on_at = t
        else:
            assert t - on_at <= r.cfg.LOCK_MAX_ON_MS


def test_obstruction_while_closing_reopens():
    r = opened(Rig())
    r.hw.leaves[0].block_at = r.door.open_steps // 2       # a dog in the doorway
    r.cmd("CLOSE")
    assert r.run_to("obstructed", 10000)
    assert "reason=stall" in r.states()[-1]
    assert r.run_to("open", 10000)
    assert "reason=reopened" in r.states()[-1]
    # The motor skipped while blocked, so it overshoots a little on the way back
    # (no encoder); the next close re-zeroes it at the sensor.
    over = r.hw.leaves[0].pos - r.door.open_steps
    assert 0 <= over <= 40, over
    r.hw.leaves[0].block_at = None
    r.cmd("CLOSE")
    assert r.run_to("closed")
    r.run(500)
    assert [l.pos for l in r.hw.leaves] == [0, 0]
    assert [m.pos for m in r.door.movers] == [0, 0]


def test_obstruction_caught_by_sensor_when_stallguard_misses_it():
    r = opened(Rig())
    r.hw.stall_diag = False                                 # StallGuard not working
    r.hw.leaves[0].block_at = 40                            # caught near the frame
    r.cmd("CLOSE")
    assert r.run_to("obstructed", 10000)
    assert "reason=no_sensor" in r.states()[-1]
    # the motor skipped, so the count no longer matches the leaf: say so, don't guess
    assert r.run_to("open", 10000) or r.state() == "obstructed"


def test_no_closed_report_without_the_sensor():
    r = opened(Rig())
    r.hw.sensor_broken = True
    r.cmd("CLOSE")
    r.run(6000)
    assert "STATE closed" not in " ".join(r.states()[-3:])
    assert r.state() in ("obstructed", "open")


def test_open_during_close_reverses():
    r = opened(Rig())
    r.cmd("CLOSE")
    r.run(400)
    assert r.state() == "closing"
    r.cmd("OPEN")
    assert r.run_to("open")
    assert [l.pos for l in r.hw.leaves] == [r.door.open_steps] * 2
    assert r.door.movers[0].pos == r.hw.leaves[0].pos


def test_stop_holds_position():
    r = Rig()
    r.cmd("OPEN")
    r.run(500)
    assert r.cmd("STOP")[-1] == "OK STOP"
    r.run(300)
    assert r.state() == "stopped"
    p = [l.pos for l in r.hw.leaves]
    assert 0 < p[0] < r.door.open_steps
    assert all(l.enabled for l in r.hw.leaves)
    r.run(1000)
    assert [l.pos for l in r.hw.leaves] == p
    r.cmd("CLOSE")
    assert r.run_to("closed")


def test_watchdog_closes_when_pi_goes_quiet():
    r = opened(Rig())
    r.run(r.cfg.WATCHDOG_S * 1000 - 1000)
    assert r.state() == "open"
    r.run(3000)
    assert r.state() in ("closing", "closed")
    assert "reason=watchdog" in " ".join(r.states())
    assert r.run_to("closed", keepalive=False)


def test_watchdog_retries_a_blocked_close_then_gives_up():
    r = opened(Rig())
    r.hw.leaves[1].block_at = r.door.open_steps // 2
    r.run((r.cfg.WATCHDOG_S + 3 + (r.cfg.RETRY_CLOSE_S + 5) * 4) * 1000)
    obstructions = [s for s in r.states() if s.startswith("STATE obstructed")]
    assert len(obstructions) == r.cfg.MAX_CLOSE_TRIES
    assert r.state() == "open"


def test_boot_not_closed_needs_a_homing_close():
    half = Rig().door.open_steps // 2
    r = Rig(leaf_pos=(half, half))
    assert r.state() == "unknown"
    assert r.cmd("OPEN") == ["ERR OPEN not_homed"]
    r.cmd("CLOSE")
    assert "reason=homing" in r.states()[-1]
    assert r.run_to("closed")
    assert [l.pos for l in r.hw.leaves] == [0, 0]
    assert [m.pos for m in r.door.movers] == [0, 0]
    opened(r)
    assert [l.pos for l in r.hw.leaves] == [r.door.open_steps] * 2


def test_watchdog_homes_after_boot_with_no_pi():
    half = Rig().door.open_steps // 2
    r = Rig(leaf_pos=(half, half))
    r.run((r.cfg.WATCHDOG_S + 15) * 1000)
    assert r.state() == "closed"


def test_low_voltage_refuses_open():
    r = Rig(vin=9.0)
    assert r.cmd("OPEN") == ["ERR OPEN low_voltage"]
    assert r.state() == "closed"


def test_driver_failure_is_a_fault_until_it_answers():
    r = Rig(start=False)
    r.hw.drivers[1].fail = True
    r.door.start()
    assert r.state() == "fault" and "reason=driver" in r.states()[-1]
    assert r.cmd("OPEN") == ["ERR OPEN fault"]
    r.hw.drivers[1].fail = False
    r.run((r.cfg.DRIVER_RETRY_S + 1) * 1000)
    assert r.state() == "closed"


def test_stuck_step_generator_is_a_timeout_fault():
    r = Rig()
    for s in r.hw.steppers:
        s.run_until = lambda us: None                         # nothing ever finishes
    r.cmd("OPEN")
    r.run((r.cfg.MOVE_TIMEOUT_S + 1) * 1000)
    assert r.state() == "fault" and "reason=timeout" in r.states()[-1]
    assert not r.hw.lock_state and not any(l.enabled for l in r.hw.leaves)


def test_protocol_lines():
    r = Rig()
    assert r.cmd("PING") == ["PONG"]
    assert r.cmd("STATUS")[0].startswith("STATE closed lock=1 v=12.0 pos=0,0")
    assert r.cmd("BOGUS") == ["ERR BOGUS unknown_command"]
    assert r.cmd("") == []
    assert r.cmd("open")[-1] == "OK OPEN"                      # case-insensitive


def test_right_leaf_without_sensor_homes_against_its_stop():
    cfg = make_cfg()
    r = Rig(cfg, leaf_pos=(100, 500))
    r.cmd("CLOSE")
    assert r.run_to("closed")
    assert [l.pos for l in r.hw.leaves] == [0, 0]
    assert r.door.movers[1].pos == 0
