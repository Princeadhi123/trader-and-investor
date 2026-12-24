"""Who may use the API: a session cookie once a password is set, otherwise only this computer.

On a server (PUBLIC_ADDRESS) every visitor seems to come from this computer, because the web server in front passes them on. So
there the password is the only way in, and it is chosen on the server:  python main.py --set-password"""
import ipaddress
import re
import socket
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.requests import HTTPConnection

from engine import config
from engine.accounts import SESSION_DAYS, Accounts, LoginError, TooManyTries, min_length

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
    if config.PUBLIC_ADDRESS or "x-forwarded-for" in connection.headers:
        return False
    return connection.client is None or connection.client.host in {*LOCAL, "testclient"}


def own_address(host: Optional[str]) -> bool:
    """Whether the visitor called this computer by its own name. A website could point its name here to get past the browser's rules."""
    if config.PUBLIC_ADDRESS:
        return (host or "").lower().removesuffix(":443") == config.PUBLIC_ADDRESS.removeprefix("https://")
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
    if config.PUBLIC_ADDRESS:
        return origin is None or origin.lower() == config.PUBLIC_ADDRESS
    return origin is None or origin in (f"http://{host}", f"https://{host}") or origin in DEV_PAGES


def readable(address: str) -> bool:
    """Whether this can be a PUBLIC_ADDRESS. Without encryption the password could be read on the way."""
    return bool(re.fullmatch(r"https://(?:[a-z0-9.-]+|\[[0-9a-f:]+\])(?::\d{1,5})?", address))


def _visitor(request: Request) -> str:
    """Whose wrong passwords are counted together. On a server each address by itself, so that a stranger cannot lock you out.
    The web server in front names the address, and uvicorn puts it into `client`."""
    if not config.PUBLIC_ADDRESS or request.client is None:
        return ""
    try:
        address = ipaddress.ip_address(request.client.host)
    except ValueError:
        return ""
    return str(ipaddress.ip_network(f"{address}/64", strict=False)) if address.version == 6 else str(address)       # one home has a whole /64


class Password(BaseModel):
    password: str = Field("", max_length=200)
    current: str = Field("", max_length=200)


def _remember(response: Response, token: str) -> dict:
    # HttpOnly: no script can read it. Strict: it is never sent along from another website.
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86_400, httponly=True, samesite="strict", path="/", secure=bool(config.PUBLIC_ADDRESS))
    return {"ok": True}


def _try(action, *args, refused: int = 400):
    try:
        return action(*args)
    except TooManyTries as exc:
        raise HTTPException(429, str(exc)) from None
    except LoginError as exc:
        raise HTTPException(refused, str(exc)) from None


@router.get("")
def state(request: Request):
    """What the dashboard shows first: the welcome page, the sign-in page or the dashboard."""
    accounts = accounts_of(request)
    if config.PUBLIC_ADDRESS and not allowed(request):
        return {"signed_in": False, "first_visit": False}      # anybody can ask this, so it says nothing else
    return {"password_set": accounts.has_password, "first_visit": not accounts.asked and not config.PUBLIC_ADDRESS,
            "signed_in": allowed(request), "on_server": bool(config.PUBLIC_ADDRESS), "min_length": min_length()}


@router.post("")
def sign_in(body: Password, request: Request, response: Response):
    return _remember(response, _try(accounts_of(request).sign_in, body.password, _visitor(request), refused=401))


@router.delete("")
def sign_out(request: Request, response: Response):
    accounts_of(request).sign_out(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.put("/password")
def choose_password(body: Password, request: Request, response: Response):
    """The first password, or a new one. Changing it needs the current one."""
    _only_here(request)
    return _remember(response, _try(accounts_of(request).set_password, body.password, body.current, _visitor(request)))


@router.post("/skip")
def not_now(request: Request):
    _only_here(request)
    accounts_of(request).skip()
    return {"ok": True}


@router.post("/remove")
def remove_password(body: Password, request: Request, response: Response):
    _only_here(request)
    if config.PUBLIC_ADDRESS:
        raise HTTPException(400, "On a server the password can only be changed, not removed.")
    _try(accounts_of(request).remove_password, body.current)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


def _only_here(request: Request) -> None:
    if not allowed(request):
        raise HTTPException(401, "Sign in first")
