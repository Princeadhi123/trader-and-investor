"""Who gets in. Without a password only this computer; with one nobody without a session."""
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import main
from api import auth
from engine import accounts
from engine.trading_engine import TradingEngine

SECRET, OTHER = "correct horse battery", "another long password"
LIVE = "ws://127.0.0.1:8010/ws"


@pytest.fixture(autouse=True)
def cheap_hash(monkeypatch):
    monkeypatch.setattr(accounts, "SCRYPT", {"n": 2, "r": 1, "p": 1})


@pytest.fixture
def client(db, monkeypatch):
    async def nothing(self):
        return None
    monkeypatch.setattr(TradingEngine, "start", nothing)
    monkeypatch.setattr(main, "TradingEngine", lambda: TradingEngine(db))
    with TestClient(main.app, base_url="http://127.0.0.1:8010") as c:
        yield c


def test_the_first_visit_asks_and_not_now_is_respected(client):
    assert client.get("/api/session").json() == {"password_set": False, "first_visit": True, "signed_in": True, "on_server": False, "min_length": 8}
    client.post("/api/session/skip")
    assert client.get("/api/session").json()["first_visit"] is False and client.get("/api/events").status_code == 200


def test_with_a_password_everything_is_closed_until_you_sign_in(client):
    assert client.put("/api/session/password", json={"password": SECRET}).status_code == 200
    assert client.get("/api/events").status_code == 200                       # the one who chose it is signed in
    client.cookies.clear()
    for method, path in (("get", "/api/events"), ("get", "/api/status"), ("put", "/api/settings"), ("post", "/api/backtest"), ("get", "/api/arena")):
        assert getattr(client, method)(path).status_code == 401, path
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(LIVE) as socket:
        socket.receive_json()
    assert refused.value.code == 1008
    assert client.post("/api/session", json={"password": "wrong"}).status_code == 401      # deploy/fail2ban-filter.conf looks for it
    assert client.post("/api/session", json={"password": SECRET}).status_code == 200
    assert client.get("/api/events").status_code == 200
    with client.websocket_connect(LIVE) as socket:
        assert "version" in socket.receive_json()


@pytest.mark.parametrize("host", ["127.0.0.1:8010/x?", "127.0.0.1:8010/api/session?", "localhost#", "127.0.0.1:8010@evil.example", "evil.example", "[::1", " "])
def test_a_made_up_address_does_not_get_past_the_door(client, host):
    client.put("/api/session/password", json={"password": SECRET})
    client.cookies.clear()
    for path in ("/api/events", "/api/status", "/api/trades"):
        assert client.get(path, headers={"Host": host}).status_code in (400, 401), path
    assert client.put("/api/settings", json={"running": False}, headers={"Host": host}).status_code in (400, 401)
    assert main.app.state.engine.settings["running"]


def test_other_devices_reach_it_only_if_it_was_opened_to_them(monkeypatch):
    names = ("127.0.0.1:8010", "localhost", "[::1]:8010", "192.168.1.20:8010", "evil.example:8010", None)
    assert [auth.own_address(n) for n in names] == [True, True, True, False, False, False]
    monkeypatch.setattr(auth.config, "HOST", "0.0.0.0")
    assert [auth.own_address(n) for n in names] == [True, True, True, True, False, False]


def test_an_open_page_hears_that_the_session_ended(client):
    client.put("/api/session/password", json={"password": SECRET})
    with client.websocket_connect(LIVE) as socket:
        socket.receive_json()
        client.delete("/api/session")
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
    assert closed.value.code == 1008


def test_other_programs_on_this_computer_cannot_steer_it(client):
    answers = {origin: client.post("/api/session/skip", headers={"Origin": origin}).status_code
               for origin in ("http://127.0.0.1:8010", "http://localhost:5174", "http://127.0.0.1:3000", "http://localhost", "null", "http://[::1")}
    assert list(answers.values()) == [200, 200, 403, 403, 403, 403]


def test_the_cookie_cannot_be_read_by_scripts_or_sent_by_other_sites(client):
    cookie = client.put("/api/session/password", json={"password": SECRET}).headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_signing_out_ends_the_session_on_the_server(client):
    client.put("/api/session/password", json={"password": SECRET})
    stolen = client.cookies[auth.COOKIE]
    client.delete("/api/session")
    client.cookies.clear()
    assert client.get("/api/events", headers={"Cookie": f"{auth.COOKIE}={stolen}"}).status_code == 401


def test_changing_the_password_needs_the_old_one_and_signs_out_the_others(client):
    client.put("/api/session/password", json={"password": SECRET})
    old = client.cookies[auth.COOKIE]
    assert client.put("/api/session/password", json={"password": OTHER, "current": "wrong"}).status_code == 400
    assert client.put("/api/session/password", json={"password": OTHER, "current": SECRET}).status_code == 200
    assert client.get("/api/events").status_code == 200
    client.cookies.clear()
    assert client.get("/api/events", headers={"Cookie": f"{auth.COOKIE}={old}"}).status_code == 401
    assert client.put("/api/session/password", json={"password": SECRET}).status_code == 401          # and strangers cannot set one
    assert client.post("/api/session/remove", json={}).status_code == 401


def test_removing_the_password_opens_it_for_this_computer_again(client):
    client.put("/api/session/password", json={"password": SECRET})
    assert client.post("/api/session/remove", json={"current": "wrong"}).status_code == 400
    assert client.post("/api/session/remove", json={"current": SECRET}).status_code == 200
    client.cookies.clear()
    assert client.get("/api/events").status_code == 200


def test_guessing_is_slowed_down(client, monkeypatch):
    client.put("/api/session/password", json={"password": SECRET})
    client.cookies.clear()
    answers = [client.post("/api/session", json={"password": f"guess {i}"}).status_code for i in range(accounts.TRIES + 1)]
    assert answers == [401] * accounts.TRIES + [429]
    assert client.post("/api/session", json={"password": SECRET}).status_code == 429        # the right one has to wait too


def test_other_websites_cannot_set_a_password(client):
    assert client.put("/api/session/password", json={"password": SECRET}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert not main.app.state.accounts.has_password


def test_a_password_is_never_repeated_in_an_answer(client):
    for text in ('"eight letters \\ud83d"', '"' + "secret" * 50 + '"', '["a secret list"]'):          # half an emoji, too long, no text
        answer = client.put("/api/session/password", content='{"password": %s}' % text, headers={"Content-Type": "application/json"})
        assert answer.status_code == 422 and "letters" not in answer.text and "secret" not in answer.text


@pytest.mark.parametrize("bad", ["", "short", "x" * 201])
def test_weak_or_endless_passwords_are_refused(client, bad):
    assert client.put("/api/session/password", json={"password": bad}).status_code in (400, 422)


def test_the_database_holds_nothing_that_opens_the_door(db):
    login = accounts.Accounts(db)
    token = login.set_password(SECRET)
    stored = db.row("SELECT value FROM store WHERE key = 'login'")["value"]
    assert SECRET not in stored and token not in stored
    assert login.allows(token) and not login.allows("guess") and not login.allows(None)
    assert accounts.forget_password(db) and not login.has_password and not login.asked


def test_a_session_ends_after_a_month(db, monkeypatch):
    login = accounts.Accounts(db)
    token = login.set_password(SECRET)
    later = accounts.time.time() + accounts.SESSION_DAYS * 86_400 + 1
    monkeypatch.setattr(accounts.time, "time", lambda: later)
    assert not login.allows(token)
