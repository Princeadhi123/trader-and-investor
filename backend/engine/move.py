"""Takes the accounts, prices and scores to another computer, in one file:  python main.py --pack FILE,  there  --unpack FILE.

The password is left behind, and so are the keys in .env. An unpacked file never replaces accounts that have traded. After packing,
the engine does not start here any more, because two engines would trade the same accounts in two different ways:  --here  allows it.
"""
import datetime as dt
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from engine import config
from engine.accounts import KEY

ACCOUNTS = "trading.db"
LEFT = {"backups"}                                             # folders
MOVED = "moved.txt"                                            # there since the accounts were packed
LEFT_ENDINGS = (".log", ".lock", "-wal", "-shm", ".part", ".tmp")
LARGEST = 5_000_000_000                                        # bytes, when unpacked


class MoveError(ValueError):
    """The message is shown to the user."""


def _copy(source: Path, target: Path) -> None:
    """A database as it is now, with what is still in its side files."""
    a, b = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True), sqlite3.connect(target)
    try:
        a.backup(b)
    finally:
        a.close()
        b.close()


def _trades(path: Path) -> int:
    db = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise MoveError("The accounts in it are damaged.")
        return db.execute("SELECT count(*) FROM orders").fetchone()[0]
    except sqlite3.DatabaseError:
        raise MoveError("The accounts in it cannot be read.") from None
    finally:
        db.close()


def pack(target: Path) -> str:
    if target.exists():
        raise MoveError(f"{target} exists already.")
    if not config.DATABASE_PATH.exists():
        raise MoveError("There are no accounts here yet.")
    part = target.with_name(target.name + ".part")
    try:
        with tempfile.TemporaryDirectory() as folder, zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as file:
            copy = Path(folder) / "copy.db"
            _copy(config.DATABASE_PATH, copy)
            db = sqlite3.connect(copy)
            db.execute("DELETE FROM store WHERE key = ?", (KEY,))
            db.commit()
            db.execute("VACUUM")                               # so that nothing of the password is left in the file
            db.close()
            trades = _trades(copy)
            file.write(copy, ACCOUNTS)
            for path in sorted(p for p in config.DATA_DIR.rglob("*") if p.is_file()):
                name = path.relative_to(config.DATA_DIR)
                if path == config.DATABASE_PATH or name.as_posix() == ACCOUNTS or LEFT & set(name.parts) or path.name == MOVED or path.name.endswith(LEFT_ENDINGS):
                    continue
                if path.suffix == ".db":
                    copy.unlink()
                    _copy(path, copy)
                    file.write(copy, name.as_posix())
                else:
                    file.write(path, name.as_posix())
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)
    (config.DATA_DIR / MOVED).write_text(dt.date.today().isoformat(), encoding="utf-8")
    return (f"{target} holds the accounts with {trades} orders ({target.stat().st_size / 1e6:,.0f} MB). The password and your keys are not in it. "
            "The engine does not start here any more, unless you say  python main.py --here")


def moved() -> str:
    """The day the accounts were packed here, or nothing."""
    path = config.DATA_DIR / MOVED
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def stay() -> None:
    (config.DATA_DIR / MOVED).unlink(missing_ok=True)


def unpack(source: Path) -> str:
    if not zipfile.is_zipfile(source):
        raise MoveError(f"{source} is not a file made by --pack.")
    if config.DATABASE_PATH.exists() and _trades(config.DATABASE_PATH):
        raise MoveError(f"The accounts here have traded already. Move {config.DATABASE_PATH} away first if you do not need them.")
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(source) as file, tempfile.TemporaryDirectory(dir=config.DATA_DIR) as folder:
        names = [i.filename for i in file.infolist() if not i.is_dir()]
        if ACCOUNTS not in names or any(PurePosixPath(n).is_absolute() or ".." in PurePosixPath(n).parts or "\\" in n or ":" in n for n in names):
            raise MoveError(f"{source} is not a file made by --pack.")
        if sum(i.file_size for i in file.infolist()) > LARGEST:
            raise MoveError(f"{source} is too large.")
        for name in names:                                     # everything first, so that a full disk or a broken file changes nothing
            (Path(folder) / name).parent.mkdir(parents=True, exist_ok=True)
            try:
                with file.open(name) as a, open(Path(folder) / name, "wb") as b:
                    shutil.copyfileobj(a, b)
            except zipfile.BadZipFile:
                raise MoveError(f"{source} is damaged. Copy it again.") from None
        trades = _trades(Path(folder) / ACCOUNTS)
        for name in sorted(names, key=lambda n: n == ACCOUNTS):         # the accounts last
            target = config.DATABASE_PATH if name == ACCOUNTS else config.DATA_DIR / name
            target.parent.mkdir(parents=True, exist_ok=True)
            for ending in ("-wal", "-shm"):
                target.with_name(target.name + ending).unlink(missing_ok=True)
            (Path(folder) / name).replace(target)
    stay()
    return f"The accounts are here, with {trades} orders. Next: python main.py --set-password"
