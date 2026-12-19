from petdoor.policy import Policy


def p(**kw):
    x = Policy(hold_open_s=10, manual_hold_s=60, retry_close_s=15, max_close_tries=3,
               paw_enabled={"outside": True}, **kw)
    x.controller_online = True
    x.door = "closed"
    return x


def test_recognised_opens_then_closes_after_hold():
    x = p()
    d = x.recognized(100, 0.9)
    assert d.command == "open" and d.event["decision"] == "opened"
    x.door_state(101, "open")
    assert x.tick(109).command is None
    d = x.tick(110)
    assert d.command == "close" and d.event["kind"] == "auto_close"
    assert x.tick(111).command is None        # only once


def test_dog_still_in_view_keeps_it_open():
    x = p()
    x.recognized(100, 0.9)
    x.door_state(101, "open")
    x.dog_still_here(108)
    assert x.tick(110).command is None
    assert x.tick(118).command == "close"


def test_locked_ignores_camera_and_paw_but_not_manual():
    x = p()
    assert x.set_mode("locked", 0).command == "close"
    assert x.recognized(1, 0.99).command is None
    d = x.paw(2, "outside")
    assert d.command is None and "locked" in d.event["decision"]
    assert x.manual(3, "open").command == "open"
    x.door_state(4, "open")
    assert x.tick(62).command is None and x.tick(63).command == "close"


def test_paw_button_off():
    x = p()
    x.set_paw("outside", False)
    d = x.paw(1, "outside")
    assert d.command is None and "off" in d.event["decision"]
    assert x.paw(1, "inside").command is None          # unknown buttons are off


def test_open_mode_holds_and_resends_at_most_every_10s():
    x = p()
    assert x.set_mode("open", 0).command == "open"
    x.door_state(1, "open")
    assert x.tick(500).command is None                 # never auto-closes
    x.door_state(501, "closed")                         # something closed it
    assert x.tick(502).command == "open"
    assert x.tick(503).command is None
    assert x.tick(512).command == "open"


def test_manual_close_in_open_mode_switches_to_auto():
    x = p()
    x.set_mode("open", 0)
    d = x.manual(5, "close")
    assert d.command == "close" and x.mode == "auto"


def test_back_to_auto_closes_a_held_door():
    x = p()
    x.set_mode("open", 0)
    x.door_state(1, "open")
    assert x.set_mode("auto", 2).command is None
    assert x.tick(12).command == "close"


def test_obstruction_retries_then_gives_up():
    x = p()
    x.recognized(0, 0.9)
    x.door_state(1, "open")
    assert x.tick(10).command == "close"
    x.door_state(11, "closing")
    d = x.door_state(12, "obstructed")
    assert d.event["kind"] == "alert" and x.close_at == 27
    assert x.tick(27).command == "close"
    x.door_state(28, "closing"); x.door_state(29, "obstructed")
    x.tick(44); x.door_state(45, "closing")
    d = x.door_state(46, "obstructed")
    assert x.gave_up and x.close_at is None and "stopped trying" in d.event["detail"]
    assert x.tick(1000).command is None


def test_controller_offline_does_not_send():
    x = p()
    x.controller_online = False
    d = x.recognized(0, 0.9)
    assert d.command is None and "offline" in d.event["decision"]


def fresh(mode):
    """A policy as built after a service restart: saved mode, nothing else known."""
    x = Policy(hold_open_s=10, manual_hold_s=60, retry_close_s=15, max_close_tries=3,
               paw_enabled={"outside": True}, mode=mode)
    x.link(True)
    return x


def test_restart_auto_with_door_open_schedules_close():
    x = fresh("auto")
    assert x.door_state(100, "open").command is None
    assert x.close_at == 110
    assert x.tick(109).command is None
    assert x.tick(110).command == "close"


def test_restart_locked_with_door_open_closes_now():
    x = fresh("locked")
    assert x.door_state(100, "open").command == "close"
    x2 = fresh("locked")
    assert x2.door_state(100, "unknown").command == "close"   # Pico restarted mid-swing


def test_restart_door_closed_does_nothing():
    for mode in ("auto", "locked"):
        x = fresh(mode)
        assert x.door_state(100, "closed").command is None and x.close_at is None


def test_resync_only_once_then_after_link_loss():
    x = fresh("locked")
    assert x.door_state(100, "open").command == "close"
    assert x.door_state(101, "open").command is None        # not repeated on every state
    x.link(False)
    x.link(True)
    assert x.door_state(200, "open").command == "close"      # controller came back: check again


def test_restart_open_mode_leaves_it_to_tick():
    x = fresh("open")
    assert x.door_state(100, "open").command is None and x.close_at is None
