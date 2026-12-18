import threading
import time

from petdoor import controller
from petdoor.controller import parse_line


def test_parse():
    assert parse_line("STATE open locked=1\r\n") == ("state", {"door": "open", "locked": "1"})
    assert parse_line("state Obstructed") == ("state", {"door": "obstructed"})
    assert parse_line("PONG") == ("pong", {})
    assert parse_line("ERR OPEN not homed") == ("err", {"command": "OPEN", "reason": "not homed"})
    assert parse_line("STATE flying") is None
    assert parse_line("garbage") is None
    assert parse_line("") is None


def test_link_with_mock_controller():
    states, online = [], []
    got = threading.Event()

    def on_state(s):
        states.append(s["door"])
        if s["door"] == "open":
            got.set()
    port = controller.MockPort(travel_s=0.2)
    link = controller.Link(port, on_state, online.append, ping_s=0.1, offline_after_s=1)
    link.start()
    assert link.send("OPEN")
    assert got.wait(3)
    assert states[0] == "closed" and "opening" in states and states[-1] == "open"
    assert online == [True]
    link.stop()
