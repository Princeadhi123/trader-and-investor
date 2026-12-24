"""The dashboard on a server, where every visitor seems to come from the same computer, and the move to it."""
import sqlite3
import zipfile

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

import main
from api import auth
from engine import accounts, config, move
from engine.db import Database
from engine.trading_engine import TradingEngine

SECRET, HOME = "correct horse battery", "https://203.0.113.10:8443"


@pytest.fixture
def client(db, monkeypatch):
    async def nothing(self):
        return None
    monkeypatch.setattr(accounts, "SCRYPT", {"n": 2, "r": 1, "p": 1})
    monkeypatch.setattr(config, "PUBLIC_ADDRESS", HOME)
    monkeypatch.setattr(TradingEngine, "start", nothing)
    monkeypatch.setattr(main, "TradingEngine", lambda: TradingEngine(db))
    with visitor("192.0.2.1") as c:
        yield c


def visitor(address):
    """Somebody whose requests come through the web server in front, the way uvicorn reads them."""
    return TestClient(ProxyHeadersMiddleware(main.app, trusted_hosts="testclient"), base_url=HOME, headers={"X-Forwarded-For": address})


# ── Who gets in ──────────────────────────────────────────────────────────────
def test_without_a_password_nobody_gets_in_or_can_choose_one(client):
    assert client.get("/api/session").json() == {"password_set": False, "first_visit": False, "signed_in": False, "on_server": True, "min_length": 12}
    for method, path in (("get", "/api/status"), ("get", "/api/trades"), ("post", "/api/session/skip"), ("post", "/api/session/remove"), ("put", "/api/session/password")):
        answer = getattr(client, method)(path, **({"json": {"password": SECRET}} if method != "get" else {}))
        assert answer.status_code == 401, path
    assert "--set-password" in client.post("/api/session", json={"password": SECRET}).json()["detail"]
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws") as socket:
        socket.receive_json()


def test_the_password_opens_it_and_cannot_be_removed(client):
    main.app.state.accounts.set_password(SECRET)
    assert client.get("/api/status").status_code == 401
    cookie = client.post("/api/session", json={"password": SECRET}).headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and client.get("/api/events").status_code == 200
    assert client.post("/api/session/remove", json={"current": SECRET}).status_code == 400
    assert main.app.state.accounts.has_password
    assert client.put("/api/session/password", json={"password": "elevenchars", "current": SECRET}).status_code == 400


@pytest.mark.parametrize("host, right", [("203.0.113.10:8443", True), ("203.0.113.10", False), ("127.0.0.1:8010", False), ("localhost", False), ("evil.example:8443", False)])
def test_only_its_own_address_is_answered(client, host, right):
    assert (client.get("/api/session", headers={"Host": host}).status_code == 200) == right


@pytest.mark.parametrize("origin, right", [(HOME, True), ("https://203.0.113.10", False), ("http://203.0.113.10:8443", False), ("http://localhost:5174", False), ("null", False)])
def test_the_other_program_on_the_same_server_cannot_steer_it(client, origin, right):
    """Your crypto bot can have the same address with another port. Browsers send the cookie there too, but not under this origin."""
    main.app.state.accounts.set_password(SECRET)
    assert (client.post("/api/session", json={"password": SECRET}, headers={"Origin": origin}).status_code == 200) == right


def test_a_stranger_who_guesses_does_not_lock_you_out(client):
    main.app.state.accounts.set_password(SECRET)
    stranger, neighbour = visitor("2001:db8::1"), visitor("2001:db8::2")
    guesses = [stranger.post("/api/session", json={"password": f"guess {i}"}).status_code for i in range(accounts.TRIES + 1)]
    assert guesses[-1] == 429 and neighbour.post("/api/session", json={"password": "guess"}).status_code == 429        # the same home
    assert visitor("198.51.100.7").post("/api/session", json={"password": SECRET}).status_code == 200


def test_a_web_server_in_front_without_public_address_opens_nothing(client, monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_ADDRESS", "")
    for address in ("198.51.100.7", "127.0.0.1", "testclient"):
        assert visitor(address).get("/api/status", headers={"Host": "127.0.0.1:8010"}).status_code == 401


@pytest.mark.parametrize("text, right", [("https://203.0.113.10", True), ("https://my-name.example:8443", True), ("https://[2001:db8::1]:8443", True),
                                         ("http://203.0.113.10", False), ("203.0.113.10", False), ("https://", False), ("https://a.example/x", False), ("https://a.example\n", False)])
def test_an_address_without_encryption_is_not_accepted(monkeypatch, capsys, text, right):
    assert auth.readable(text) == right
    if not right:
        monkeypatch.setattr(config, "PUBLIC_ADDRESS", text)
        assert main.main() == 1 and "PUBLIC_ADDRESS" in capsys.readouterr().out


def test_choosing_the_password_on_the_server(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(accounts, "SCRYPT", {"n": 2, "r": 1, "p": 1})
    monkeypatch.setattr(config, "PUBLIC_ADDRESS", HOME)
    monkeypatch.setattr(main, "Database", lambda: Database(tmp_path / "t.db"))
    monkeypatch.setattr(main.sys, "argv", ["main.py", "--set-password"])
    def choose(first, second):
        typed = iter((first, second))
        monkeypatch.setattr(main.getpass, "getpass", lambda text: next(typed))
        return main.main()
    def opens(password):
        db = Database(tmp_path / "t.db")
        try:
            return bool(accounts.Accounts(db).sign_in(password))
        except accounts.LoginError:
            return False
        finally:
            db.close()
    assert choose(SECRET, SECRET) == 0 and opens(SECRET)
    assert choose("too short", "too short") == 1 and choose(SECRET + "1", SECRET + "2") == 1 and opens(SECRET)
    assert choose(SECRET + "1", SECRET + "1") == 0 and opens(SECRET + "1") and not opens(SECRET)
    assert SECRET not in capsys.readouterr().out


# ── Moving the accounts ──────────────────────────────────────────────────────
@pytest.fixture
def old(tmp_path, monkeypatch):
    def go(name):
        folder = tmp_path / name
        folder.mkdir(exist_ok=True)
        monkeypatch.setattr(config, "DATA_DIR", folder)
        monkeypatch.setattr(config, "DATABASE_PATH", folder / "trading.db")
        return folder
    folder = go("old")
    db = Database(folder / "trading.db")
    monkeypatch.setattr(accounts, "SCRYPT", {"n": 2, "r": 1, "p": 1})
    accounts.Accounts(db).set_password(SECRET)
    db.set("holdings", [{"symbol": "XNAS.DE", "shares": 3}])
    db.run("INSERT INTO orders (time, book, symbol, side, quantity, price, fee, reason) VALUES ('2026-12-24', 'trader', 'SPY', 'buy', 1, 700, 1, 'test')")
    for name in ("daily/SPY.parquet", "engine.log", "trading.lock", "backups/a.db", "note.json"):
        (folder / name).parent.mkdir(exist_ok=True)
        (folder / name).write_bytes(b"some bytes")
    other = sqlite3.connect(folder / "filings.db")
    other.execute("CREATE TABLE t (x)")
    other.commit()
    other.close()
    yield go                                                   # while a database is still open, as after a crash
    db.close()


def test_accounts_move_without_the_password(old, tmp_path):
    file = tmp_path / "accounts.zip"
    move.pack(file)
    assert set(zipfile.ZipFile(file).namelist()) == {"trading.db", "daily/SPY.parquet", "note.json", "filings.db"}
    new = old("new")
    Database(new / "trading.db").close()                       # the engine ran there once, without trading
    assert "1 orders" in move.unpack(file)
    db = Database(new / "trading.db")
    assert db.get("holdings") == [{"symbol": "XNAS.DE", "shares": 3}] and db.get(accounts.KEY) is None and len(db.rows("SELECT * FROM orders")) == 1
    db.close()
    assert {p.name for p in new.iterdir()} >= {"daily", "filings.db", "note.json"} and not [p for p in new.iterdir() if p.name.startswith("tmp")]
    with pytest.raises(move.MoveError, match="traded already"):
        move.unpack(file)
    with pytest.raises(move.MoveError, match="exists already"):
        move.pack(file)


@pytest.mark.parametrize("names", [["trading.db", "../evil.py"], ["trading.db", "/etc/evil"], ["trading.db", "..\\evil.py"], ["trading.db", "C:evil"], ["note.json"], ["trading.db"]])
def test_a_strange_file_changes_nothing(old, tmp_path, names):
    file, new = tmp_path / "bad.zip", old("new")
    with zipfile.ZipFile(file, "w") as z:
        for name in names:
            z.writestr(zipfile.ZipInfo(name), b"no database")
    with pytest.raises(move.MoveError):
        move.unpack(file)
    assert not list(new.iterdir()) and not (tmp_path / "evil.py").exists()


def test_after_the_move_no_second_engine_starts(old, tmp_path, monkeypatch, capsys):
    move.pack(tmp_path / "accounts.zip")
    monkeypatch.setattr(main.sys, "argv", ["main.py", "--open"])
    monkeypatch.setattr(main, "reserve", lambda host, port: None)                   # as far as a start gets in this test
    monkeypatch.setattr(main.webbrowser, "open", lambda address: pytest.fail("nothing to open"))
    assert main.main() == 0 and "--here" in capsys.readouterr().out
    assert move.MOVED not in zipfile.ZipFile(tmp_path / "accounts.zip").namelist()
    monkeypatch.setattr(main.sys, "argv", ["main.py", "--here"])
    assert main.main() == 1 and "is not free" in capsys.readouterr().out and not move.moved()
    old("new")
    move.unpack(tmp_path / "accounts.zip")
    assert not move.moved()


def test_a_running_engine_is_not_packed(capsys, tmp_path):
    assert main.run_move(None, move.pack, [str(tmp_path / "a.zip")]) == 1 and "Stop the engine first" in capsys.readouterr().out
