import pytest

from petdoor.ir import IrLight


def light(**kw):
    out = []
    return IrLight(None, output=out.append, **kw), out


def test_auto_hysteresis_and_min_switch_time():
    ir, out = light(lux_on=5, lux_off=60, min_switch_s=60)
    assert out == [False]
    assert ir.update(100, 0) is False
    assert ir.update(3, 1) is True                # dark: on
    assert ir.update(40, 200) is True             # IR itself lights the scene: stays on
    assert ir.update(80, 230) is False            # daylight: off ...
    assert ir.update(2, 250) is False             # ... and not back on within 60 s
    assert ir.update(2, 291) is True
    assert out == [False, True, False, True]
    assert ir.update(None, 400) is True           # no reading: keep as is


def test_manual_modes_apply_immediately():
    ir, out = light()
    ir.set_mode("on", 0)
    assert ir.on and out[-1] is True
    assert ir.update(1000, 1) is True
    ir.set_mode("off", 2)
    assert not ir.on
    ir.set_mode("auto", 3)
    assert ir.update(1, 4) is True
    with pytest.raises(ValueError):
        ir.set_mode("disco", 5)
    with pytest.raises(ValueError):
        IrLight(None, lux_on=50, lux_off=10)


def test_stats():
    ir, _ = light()
    ir.update(12.345, 0)
    assert ir.stats() == {"ir_present": True, "ir_mode": "auto", "ir_on": False, "lux": 12.3}
    assert IrLight(None).stats()["ir_present"] is False
