import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sim import Leaf, SimHW, make_cfg, SimStepper  # noqa: E402
from motion import Mover, MIN_PERIOD_US  # noqa: E402


def rig():
    hw = SimHW(make_cfg())
    leaf = hw.leaves[0]
    leaf.enabled = True
    leaf.pos = 0
    m = Mover(hw.steppers[0], 200, 2000)
    return hw, leaf, m


def run(hw, m, ms):
    for _ in range(ms):
        hw.advance_ms(1)
        m.service()


def test_reaches_target_exactly_and_counts_match_the_leaf():
    hw, leaf, m = rig()
    m.move_to(800, 1000)
    run(hw, m, 3000)
    assert not m.moving()
    assert m.pos == 800 == leaf.pos
    m.move_to(0, 700)
    run(hw, m, 3000)
    assert m.pos == 0 == leaf.pos


def test_speed_profile_respects_limits():
    hw, leaf, m = rig()
    m.move_to(5000, 1000)
    run(hw, m, 8000)
    rates = [1e6 / p for p in hw.steppers[0].periods]
    assert min(hw.steppers[0].periods) >= MIN_PERIOD_US
    assert max(rates) <= 1000 + 1
    assert rates[0] <= 260 and rates[-1] <= 260          # starts and ends slow
    assert max(rates) >= 990                              # reaches cruise on a long move


def test_short_move_and_stop():
    hw, leaf, m = rig()
    m.move_to(3, 1000)
    run(hw, m, 200)
    assert m.pos == 3 == leaf.pos
    m.move_to(2000, 1000)
    run(hw, m, 300)
    m.stop()
    run(hw, m, 200)
    assert not m.moving()
    assert m.pos == leaf.pos and 0 < m.pos < 2000         # stops within a few segments


def test_abort_drops_queue():
    hw, leaf, m = rig()
    m.move_to(2000, 1000)
    run(hw, m, 300)
    m.abort()
    assert not m.moving()
    run(hw, m, 100)
    assert m.planned == m.pos
