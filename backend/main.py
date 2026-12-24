"""Starts the engine and serves the dashboard:  python main.py  ->  http://127.0.0.1:8010

    python main.py --open               also opens the dashboard in your browser
    python main.py --forget-password    for when you forgot it
    python main.py --set-password       chooses one here, which a server needs
    python main.py --pack FILE          puts your accounts into one file, to move to another computer
    python main.py --unpack FILE        and takes them out there
    python main.py --here               starts here all the same after they were packed
"""
import asyncio
import getpass
import json
import logging
import mimetypes
import socket
import sys
import threading
import time
import webbrowser
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response

from api import auth
from api.routes import router
from engine import accounts, config, move
from engine.db import Database
from engine.trading_engine import TradingEngine

DIST = config.BACKEND_DIR.parent / "frontend" / "dist"
# Only the dashboard's own files may run, no other page may show it inside itself, and the browser may not guess what a file is
POLICY = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
          "form-action 'self'; frame-ancestors 'none'")
HEADERS = {"X-Frame-Options": "DENY", "Content-Security-Policy": POLICY, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
mimetypes.add_type("text/javascript", ".js")                   # on some Windows computers the system calls them plain text
mimetypes.add_type("text/css", ".css")

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.engine = TradingEngine()
    app.state.accounts = accounts.Accounts(app.state.engine.db)
    await app.state.engine.start()
    yield
    await app.state.engine.stop()


app = FastAPI(title="Trader and Investor", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(request: Request, call_next):
    """One gate for the whole API: no other website, and nothing without a session once a password is set."""
    path, host = request.scope["path"], request.headers.get("host")        # request.url is made of what the visitor claims to have called
    if not auth.own_address(host):
        response = JSONResponse({"detail": "The dashboard does not have this address"}, 400)
    elif request.method not in ("GET", "HEAD") and not auth.own_page(request.headers.get("origin"), host):
        response = JSONResponse({"detail": "Requests from other websites are refused"}, 403)
    elif path.startswith("/api/") and not path.startswith("/api/session") and not await asyncio.to_thread(auth.allowed, request):
        response = JSONResponse({"detail": "Sign in first"}, 401)
    else:
        response = await call_next(request)
    response.headers.update(HEADERS)
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"          # what you own does not stay in the browser's files
    return response


@app.exception_handler(RequestValidationError)
async def refuse(request: Request, exc: RequestValidationError):
    """What is wrong with the input, without repeating it: it may be a password, or nothing that can be written down."""
    return Response(json.dumps({"detail": [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]}), 422, media_type="application/json")


@app.exception_handler(UnicodeEncodeError)
async def unreadable(request: Request, exc: UnicodeEncodeError):
    return JSONResponse({"detail": [{"loc": ["body"], "msg": "This text contains half a character"}]}, 422)


app.include_router(auth.router)
app.include_router(router)


async def goodbye(socket: WebSocket) -> None:
    """Ends when the page is closed or the engine stops. The page never says anything else."""
    while (await socket.receive())["type"] != "websocket.disconnect":
        pass


@app.websocket("/ws")
async def updates(socket: WebSocket):
    """Sends the engine's version number whenever something changed; the page then reloads its data."""
    host = socket.headers.get("host")
    if not auth.own_address(host) or not auth.own_page(socket.headers.get("origin"), host) or not auth.allowed(socket):
        await socket.close(1008)
        return
    await socket.accept()
    sent, gone = -1, asyncio.create_task(goodbye(socket))
    try:
        while not gone.done() and auth.allowed(socket):          # or until someone signs out
            version = socket.app.state.engine.version
            if version != sent:
                await socket.send_json({"version": version})
                sent = version
            await asyncio.wait([gone], timeout=1)
        if not gone.done():
            await socket.close(1008)                             # the page then asks who is signed in
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        gone.cancel()


@app.get("/{path:path}", include_in_schema=False)
def page(path: str):
    """The built dashboard. The address is only compared with the names of its files, never used as a path: on Windows
    an address like //server/share would make this computer sign in to that server."""
    files = {p.relative_to(DIST).as_posix(): p for p in DIST.rglob("*") if p.is_file()}
    if path.startswith("api/") or path.startswith("assets/") and path not in files:
        raise HTTPException(404, "There is nothing at this address.")
    if "index.html" not in files:
        raise HTTPException(503, "The dashboard is not built yet: run  npx vite build  in the frontend folder.")
    name = path if path in files else "index.html"               # every other address is a page of the dashboard
    return Response(files[name].read_bytes(), media_type=mimetypes.guess_type(name)[0],
                    headers={"Cache-Control": "max-age=31536000, immutable" if name.startswith("assets/") else "no-cache"})      # names of assets change with their content


# ── Starting ─────────────────────────────────────────────────────────────────
def lock(path: Path):
    """An open, locked file, or nothing if another copy has it. The system frees it when the program ends, however it ends."""
    path.parent.mkdir(parents=True, exist_ok=True)
    file = open(path, "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return file
    except OSError:
        file.close()
        return None


def reserve(host: str, port: int) -> Optional[socket.socket]:
    """The server's address, taken before the engine starts, or nothing if another program has it."""
    server = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
    try:
        if sys.platform == "win32":                             # otherwise Windows lets two programs share a port
            server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((host, port))
        return server
    except (OSError, OverflowError):                           # taken, or no port number at all
        server.close()
        return None


def run_move(held, work, files: list[str]) -> int:
    if not held:
        print("Stop the engine first. Otherwise it goes on trading while its accounts are moved.")
    elif len(files) != 1:
        print("Say which file:  python main.py --pack accounts.zip")
    else:
        try:
            print(work(Path(files[0])))
            return 0
        except (move.MoveError, OSError) as exc:
            print(f"Nothing was changed. {exc}")
    return 1


def ask_password() -> str:
    """Typed twice, and not shown. An error says what was wrong with it."""
    first = getpass.getpass(f"New password, at least {accounts.min_length()} characters: ")
    if getpass.getpass("The same again: ") != first:
        raise accounts.LoginError("The two are not the same.")
    return first


def main() -> int:
    if config.PUBLIC_ADDRESS and not auth.readable(config.PUBLIC_ADDRESS):
        print("PUBLIC_ADDRESS in backend/.env has to look like https://203.0.113.10 or https://my-name.example:8443")
        return 1
    if "--set-password" in sys.argv:
        database = Database()
        try:
            new = ask_password()
            if accounts.min_length() <= len(new) <= accounts.MAX_LENGTH:            # the old one is only given up for a good one
                accounts.forget_password(database)
            accounts.Accounts(database).set_password(new)
            print("The password is set. Everybody who was signed in has to sign in again.")
            return 0
        except (accounts.LoginError, EOFError, KeyboardInterrupt) as exc:
            print(f"Nothing was changed. {exc}")
            return 1
        finally:
            database.close()
    if "--forget-password" in sys.argv:
        database = Database()
        print("The password is gone. Open the dashboard to choose a new one." if accounts.forget_password(database) else "No password was set.")
        database.close()
        return 0
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(config.HOST, config.HOST)
    address = config.PUBLIC_ADDRESS or f"http://{f'[{host}]' if ':' in host else host}:{config.PORT}"
    held = lock(config.DATABASE_PATH.with_suffix(".lock"))      # two engines would trade the same accounts twice
    for action, work in (("--pack", move.pack), ("--unpack", move.unpack)):
        if action in sys.argv:
            return run_move(held, work, sys.argv[sys.argv.index(action) + 1:])
    if "--here" in sys.argv:
        move.stay()
    if move.moved():
        print(f"The accounts were moved to another computer on {move.moved()}, and the engine there trades them. A second one here would trade "
              "them differently.\nIf the other one is switched off for good:  python main.py --here")
        return 0
    if not held:
        print(f"The engine is already running. The dashboard is at {address}")
        if "--open" in sys.argv:
            webbrowser.open(address)
        return 1
    listener = reserve(config.HOST, config.PORT)
    if not listener:
        print(f"Port {config.PORT} is not free. Choose another number for PORT in backend/.env and start again.")
        return 1
    log = RotatingFileHandler(config.DATABASE_PATH.with_name("engine.log"), maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    log.setFormatter(logging.Formatter(LOG_FORMAT))
    logging.getLogger().addHandler(log)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=3))      # an open dashboard never says goodbye

    def announce() -> None:
        while not server.started:
            time.sleep(0.2)
        print(f"The dashboard is at {address}", flush=True)
        if config.PUBLIC_ADDRESS and not app.state.accounts.has_password:
            print("Nobody can sign in yet. Choose the password:  python main.py --set-password", flush=True)
        if "--open" in sys.argv:
            webbrowser.open(address)
    threading.Thread(target=announce, daemon=True).start()
    try:
        server.run(sockets=[listener])
    except KeyboardInterrupt:                                  # Ctrl+C, after everything was closed properly
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
