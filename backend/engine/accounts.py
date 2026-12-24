"""Sign-in for the dashboard. One user, one password, chosen by that user on the first visit.

Without a password only this computer can open the dashboard. With one, every request needs a session. The password
is stored as a scrypt hash, and sessions as hashes too, so the database never contains anything that opens the door.
Forgotten?  python main.py --forget-password   on this computer removes it.
"""
import hashlib
import hmac
import secrets
import threading
import time
from typing import Optional

from engine.db import Database

KEY = "login"
MIN_LENGTH, MAX_LENGTH = 8, 200
SESSION_DAYS = 30
MAX_SESSIONS = 20
TRIES, TRIES_SECONDS = 5, 15 * 60                  # wrong passwords before the next one has to wait
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}


class LoginError(ValueError):
    """The message is shown to the user."""


class TooManyTries(LoginError):
    pass


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, dklen=32, **SCRYPT)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Accounts:
    def __init__(self, db: Database):
        self.db = db
        self._lock = threading.Lock()              # one check at a time: also slows down guessing
        self._failed: list[float] = []

    def _state(self) -> dict:
        return self.db.get(KEY) or {}

    @property
    def has_password(self) -> bool:
        return bool(self._state().get("hash"))

    @property
    def asked(self) -> bool:
        """Whether the first visit is over: a password was chosen, or "not now"."""
        return bool(self._state())

    # ── Password ─────────────────────────────────────────────────────────────
    def _check(self, password: str) -> None:
        now, state = time.monotonic(), self._state()
        self._failed = [t for t in self._failed if now - t < TRIES_SECONDS]
        if len(self._failed) >= TRIES:
            wait = int((TRIES_SECONDS - (now - self._failed[0])) // 60) + 1
            raise TooManyTries(f"Too many wrong passwords. Try again in {wait} minutes.")
        known = _hash(password[:MAX_LENGTH], bytes.fromhex(state["salt"]))
        if not hmac.compare_digest(known, bytes.fromhex(state["hash"])):
            self._failed.append(now)
            raise LoginError("That password is not right.")
        self._failed = []

    def set_password(self, new: str, current: str = "") -> str:
        """Choose or change the password. All other devices are signed out. Returns a new session."""
        with self._lock:
            if self.has_password:
                self._check(current)
            if not MIN_LENGTH <= len(new) <= MAX_LENGTH:
                raise LoginError(f"Use at least {MIN_LENGTH} characters.")
            salt = secrets.token_bytes(16)
            self.db.set(KEY, {"salt": salt.hex(), "hash": _hash(new, salt).hex(), "sessions": {}})
            return self._open_session()

    def remove_password(self, current: str) -> None:
        with self._lock:
            if self.has_password:
                self._check(current)
            self.db.set(KEY, {"skipped": True})

    def skip(self) -> None:
        with self._lock:
            if not self.has_password:
                self.db.set(KEY, {"skipped": True})

    # ── Sessions ─────────────────────────────────────────────────────────────
    def _open_session(self) -> str:
        token, state, now = secrets.token_urlsafe(32), self._state(), time.time()
        alive = {k: until for k, until in state.get("sessions", {}).items() if until > now}
        alive[_digest(token)] = now + SESSION_DAYS * 86_400
        state["sessions"] = dict(sorted(alive.items(), key=lambda s: -s[1])[:MAX_SESSIONS])
        self.db.set(KEY, state)
        return token

    def sign_in(self, password: str) -> str:
        with self._lock:
            if not self.has_password:
                raise LoginError("No password has been chosen yet.")
            self._check(password)
            return self._open_session()

    def sign_out(self, token: Optional[str]) -> None:
        with self._lock:
            state = self._state()
            if token and state.get("sessions", {}).pop(_digest(token), None):
                self.db.set(KEY, state)

    def allows(self, token: Optional[str]) -> bool:
        """True without a password (then only this computer can reach the server), or with a valid session."""
        state = self._state()
        if not state.get("hash"):
            return True
        return bool(token) and state.get("sessions", {}).get(_digest(token), 0) > time.time()


def forget_password(db: Database) -> bool:
    """For someone at this computer who forgot it. The next visit asks for a new one."""
    had = bool((db.get(KEY) or {}).get("hash"))
    db.run("DELETE FROM store WHERE key = ?", KEY)
    return had
