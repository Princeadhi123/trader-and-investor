"""Who may use the API: a session cookie once a password is set, otherwise only this computer."""
import ipaddress
import re
import socket
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.requests import HTTPConnection

from engine import config
from engine.accounts import SESSION_DAYS, Accounts, LoginError, TooManyTries

router = APIRouter(prefix="/api/session")
COOKIE = "trader_and_investor"                                 # all programs on this computer share their cookies, so not just "session"
LOCAL = {"127.0.0.1", "localhost", "::1", config.HOST}
DEV_PAGES = {"http://localhost:5174", "http://127.0.0.1:5174"}      # frontend/vite.config.js, for working on the pages


def accounts_of(connection: HTTPConnection) -> Accounts:
    return connection.app.state.accounts


def allowed(connection: HTTPConnection) -> bool:
    """Every API request and the live connection go through this one check."""
    accounts = accounts_of(connection)
    if accounts.has_password:
        return accounts.allows(connection.cookies.get(COOKIE))
    return connection.client is None or connection.client.host in {*LOCAL, "testclient"}


def own_address(host: Optional[str]) -> bool:
    """Whether the visitor called this computer by its own name. A website could point its name here to get past the browser's rules."""
    found = re.fullmatch(r"(?:\[([0-9a-fA-F:.]+)\]|([\w.-]+))(?::\d+)?", host or "")
    if not found:
        return False
    name = (found[1] or found[2]).lower()
    if name in LOCAL or config.HOST not in ("0.0.0.0", "::"):
        return name in LOCAL
    try:                                                       # open to the network: this computer's number or name
        return bool(ipaddress.ip_address(name))
    except ValueError:
        return name == socket.gethostname().lower()


def own_page(origin: Optional[str], host: Optional[str]) -> bool:
    """Other websites open in your browser must not be able to steer the engine, nor pages of other programs on this computer."""
    return origin is None or origin in (f"http://{host}", f"https://{host}") or origin in DEV_PAGES


class Password(BaseModel):
    password: str = Field("", max_length=200)
    current: str = Field("", max_length=200)


def _remember(response: Response, token: str) -> dict:
    # HttpOnly: no script can read it. Strict: it is never sent along from another website.
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86_400, httponly=True, samesite="strict", path="/")
    return {"ok": True}


def _try(action, *args):
    try:
        return action(*args)
    except TooManyTries as exc:
        raise HTTPException(429, str(exc)) from None
    except LoginError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("")
def state(request: Request):
    """What the dashboard shows first: the welcome page, the sign-in page or the dashboard."""
    accounts = accounts_of(request)
    return {"password_set": accounts.has_password, "first_visit": not accounts.asked, "signed_in": allowed(request)}


@router.post("")
def sign_in(body: Password, request: Request, response: Response):
    return _remember(response, _try(accounts_of(request).sign_in, body.password))


@router.delete("")
def sign_out(request: Request, response: Response):
    accounts_of(request).sign_out(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.put("/password")
def choose_password(body: Password, request: Request, response: Response):
    """The first password, or a new one. Changing it needs the current one."""
    _only_here(request)
    return _remember(response, _try(accounts_of(request).set_password, body.password, body.current))


@router.post("/skip")
def not_now(request: Request):
    _only_here(request)
    accounts_of(request).skip()
    return {"ok": True}


@router.post("/remove")
def remove_password(body: Password, request: Request, response: Response):
    _only_here(request)
    _try(accounts_of(request).remove_password, body.current)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


def _only_here(request: Request) -> None:
    if not allowed(request):
        raise HTTPException(401, "Sign in first")
