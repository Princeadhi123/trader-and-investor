"""Files that several jobs share. A reader sees the old content or the new, never half of it."""
import logging
import os
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)
_lock = threading.Lock()


def read(path: Path) -> bytes:
    with _lock:
        return path.read_bytes()


def write(path: Path, content: bytes) -> None:
    """Write beside the old file, then swap the two."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.part")
    try:
        part.write_bytes(content)
        for _ in range(20):
            try:
                with _lock:
                    os.replace(part, path)
                return
            except PermissionError:             # Windows: another process is reading it right now
                time.sleep(0.05)
        logger.warning("%s is in use and was not updated", path.name)
    finally:
        part.unlink(missing_ok=True)
