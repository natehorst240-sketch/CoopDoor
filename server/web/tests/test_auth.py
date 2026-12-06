import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import app as coopweb
import auth
from conftest import PASSWORD, FakeBridge, login, make_settings


def test_hash_roundtrip():
    h = auth.hash_password("hunter2hunter2")
    assert "$" not in h and auth.is_valid_hash(h)
    assert auth.verify_password("hunter2hunter2", h)
    assert not auth.verify_password("hunter2hunter3", h)
    assert not auth.verify_password("x", "garbage")


def test_sessions_sign_and_expire():
    s = auth.Sessions("k" * 40, "hash-a", 100)
    tok = s.issue(now=1000)
    assert s.valid(tok, now=1050)
    assert not s.valid(tok, now=1101)
    assert not s.valid(tok[:-2] + "xx", now=1050)
    assert not s.valid(None) and not s.valid("nodot")
    # Changing the password invalidates existing sessions.
    assert not auth.Sessions("k" * 40, "hash-b", 100).valid(tok, now=1050)


def test_throttle_locks_after_five_failures():
    t = auth.LoginThrottle()
    for i in range(4):
        t.failure("a", now=100 + i)
    assert t.locked_for("a", now=105) == 0
    t.failure("a", now=105)
    assert t.locked_for("a", now=106) > 0
    assert t.locked_for("b", now=106) == 0
    assert t.locked_for("a", now=105 + t.LOCK_S + 1) == 0


@pytest.mark.parametrize("origin,host,ok", [
    (None, "coop.example.com", True),
    ("https://coop.example.com", "coop.example.com", True),
    ("https://evil.example", "coop.example.com", False),
    ("null", "coop.example.com", False),
])
def test_same_origin(origin, host, ok):
    assert auth.same_origin(origin, host) is ok


def test_missing_config_refuses_to_start():
    with pytest.raises(SystemExit):
        coopweb.create_app(make_settings(password_hash=""), FakeBridge)
    with pytest.raises(SystemExit):
        coopweb.create_app(make_settings(session_secret="short"), FakeBridge)


def test_unauthenticated_is_blocked(anon):
    c, a = anon
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert c.get("/api/status").status_code == 401
    assert c.post("/api/door/open").status_code == 401
    assert c.post("/api/camera/start").status_code == 401
    assert c.get("/cam/video-stream.js").status_code == 401
    assert a.state.bridge.published == []
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws") as ws:
            ws.receive_json()


@pytest.mark.parametrize("path", ["/login", "/manifest.webmanifest", "/sw.js", "/icons/icon-192.png",
                                  "/icons/icon-512.png", "/icons/apple-touch-icon.png",
                                  "/assets/synthwave.css", "/assets/orbitron-900.woff2"])
def test_pwa_and_login_assets_are_public(anon, path):
    c, _ = anon
    assert c.get(path).status_code == 200


def test_login_flow(anon):
    c, _ = anon
    r = login(c, "wrong")
    assert r.status_code == 303 and r.headers["location"] == "/login?failed=1"
    assert c.get("/api/status").status_code == 401
    r = login(c)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert c.get("/api/status").status_code == 200
    c.post("/logout")
    assert c.get("/api/status").status_code == 401


def test_secure_cookie_behind_https_proxy(anon):
    c, _ = anon
    r = c.post("/login", data={"password": PASSWORD}, headers={"X-Forwarded-Proto": "https"},
               follow_redirects=False)
    assert "secure" in r.headers["set-cookie"].lower()


def test_login_lockout(anon):
    c, _ = anon
    for _ in range(5):
        login(c, "wrong")
    r = login(c)  # right password, but locked out
    assert r.headers["location"].startswith("/login?locked=")
    assert c.get("/api/status").status_code == 401


def test_cross_origin_post_refused(client):
    c, bridge, _ = client
    r = c.post("/api/door/open", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and bridge.published == []
    r = c.post("/api/door/open", headers={"Origin": "http://testserver"})
    assert r.status_code == 200


def test_cross_origin_websocket_refused(client):
    c, _, _ = client
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws", headers={"Origin": "https://evil.example"}) as ws:
            ws.receive_json()


def test_camera_ws_requires_live_ticket(client):
    c, _, _ = client
    for q in ["src=coop_cam", "src=coop_cam&ticket=bogus", "src=other&ticket=x"]:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(f"/cam/api/ws?{q}") as ws:
                ws.receive_text()


def test_camera_ticket_lifecycle():
    import camera

    t = camera.Tickets(60)
    tid, exp = t.issue(now=1000)
    assert exp == 1060
    assert t.remaining(tid, now=1030) == 30
    assert t.remaining(tid, now=1061) == 0
    assert t.remaining("nope", now=1030) == 0
    t.revoke(tid)
    assert t.remaining(tid, now=1030) == 0


def test_camera_player_files_allowlisted(client):
    c, _, _ = client
    assert c.get("/cam/api/config").status_code == 404
    assert c.get("/cam/stream.html").status_code == 404


def test_sliding_session_refresh():
    s = auth.Sessions("k" * 40, "h", 30 * 86400)
    tok = s.issue(now=0)
    assert not s.needs_refresh(tok, now=3600)          # fresh: no renewal
    assert s.needs_refresh(tok, now=2 * 86400)          # in use after a day: renew
    assert not s.needs_refresh(tok, now=31 * 86400)     # expired: must log in


def test_global_throttle_covers_shared_proxy_address():
    t = auth.LoginThrottle()
    for i in range(t.GLOBAL_MAX):
        t.failure(f"client-{i}", now=100)              # many different "clients"
    assert t.locked_for("someone-new", now=101) > 0
    assert t.locked_for("someone-new", now=100 + t.GLOBAL_WINDOW_S + 1) == 0


def test_lockout_uses_forwarded_client_address(anon):
    c, _ = anon
    for _ in range(5):
        c.post("/login", data={"password": "wrong"}, headers={"X-Forwarded-For": "100.64.0.9"},
               follow_redirects=False)
    r = c.post("/login", data={"password": PASSWORD}, headers={"X-Forwarded-For": "100.64.0.9"},
               follow_redirects=False)
    assert r.headers["location"].startswith("/login?locked=")
    r = c.post("/login", data={"password": PASSWORD}, headers={"X-Forwarded-For": "100.64.0.10"},
               follow_redirects=False)
    assert r.headers["location"] == "/"                 # a different client is not locked out


def test_signed_in_device_unaffected_by_lockout(client):
    c, _, _ = client
    for _ in range(31):
        c.post("/login", data={"password": "wrong"}, headers={"X-Forwarded-For": "203.0.113.5"},
               follow_redirects=False)
    assert c.get("/api/status").status_code == 200      # existing session still works


def test_unknown_asset_not_served(client):
    c, _, _ = client
    assert c.get("/assets/OFL-orbitron.txt").status_code == 404
    assert c.get("/assets/../app.py").status_code == 404
