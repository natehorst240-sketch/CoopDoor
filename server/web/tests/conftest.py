import asyncio

import pytest
from fastapi.testclient import TestClient

import app as coopweb
import auth

PASSWORD = "correct horse battery staple"
PASSWORD_HASH = auth.hash_password(PASSWORD)


def make_settings(**kw):
    base = dict(password_hash=PASSWORD_HASH, session_secret="s" * 40, camera_seconds=60,
                go2rtc_url="http://127.0.0.1:1")
    base.update(kw)
    return coopweb.Settings(**base)


class FakeBridge:
    def __init__(self, hub, settings):
        self.hub = hub
        self.published = []
        self.connected = True
        self.loop = None

    def start(self, loop):
        self.loop = loop

    def stop(self):
        pass

    def publish(self, topic, payload):
        if not self.connected:
            return False
        self.published.append((topic, payload))
        return True

    def inject(self, coro):
        asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=2)


def login(c, password=PASSWORD):
    return c.post("/login", data={"password": password}, follow_redirects=False)


@pytest.fixture
def anon():
    a = coopweb.create_app(make_settings(), FakeBridge)
    with TestClient(a) as c:
        yield c, a


@pytest.fixture
def client():
    a = coopweb.create_app(make_settings(), FakeBridge)
    with TestClient(a) as c:
        assert login(c).status_code == 303
        yield c, a.state.bridge, a.state.hub
