"""Filesystem layout, atomic writes, operation lock and logging."""
from __future__ import annotations

import os
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional


class BusyError(RuntimeError):
    """Another mutating operation is already running in this home directory."""


def default_home() -> Path:
    env = os.environ.get("URNET_HOME")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".urnet-picker"


def ensure_home(home: Optional[Path] = None) -> Path:
    home = Path(home).expanduser() if home else default_home()
    home.mkdir(parents=True, exist_ok=True)
    (home / "backups").mkdir(exist_ok=True)
    (home / "cache").mkdir(exist_ok=True)
    return home


def db_path(home: Path) -> Path:
    return home / "urnet.db"


def keys_path(home: Path) -> Path:
    return home / "keys.json"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def today_tag() -> str:
    return datetime.now().strftime("%Y%m%d")


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def log(msg: str) -> None:
    """Progress log on stderr. Always flushed so redirected logs show progress."""
    stamp = time.strftime("%H:%M:%S")
    print(f"[{stamp}] {msg}", file=sys.stderr, flush=True)


class OperationLock:
    """Cross-process single-writer lock for scan / lock / swap / retest.

    Uses O_CREAT|O_EXCL so it works on Windows without fcntl. A stale lock
    older than ``stale_hours`` is treated as abandoned.
    """

    def __init__(self, home: Path, purpose: str = "operation", stale_hours: float = 12.0):
        self.path = Path(home) / f"{purpose}.lock"
        self.purpose = purpose
        self.stale_seconds = stale_hours * 3600
        self._held = False

    def acquire(self) -> "OperationLock":
        payload = f"pid={os.getpid()} started={now_iso()} purpose={self.purpose} id={uuid.uuid4().hex[:8]}\n"
        for _ in range(2):
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(payload)
                self._held = True
                return self
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                    info = self.path.read_text(encoding="utf-8").strip()
                except OSError:
                    continue
                if age > self.stale_seconds:
                    try:
                        self.path.unlink()
                    except OSError:
                        pass
                    continue
                raise BusyError(
                    "已有一个任务在运行，请等它结束再操作。\n"
                    f"锁文件: {self.path}\n当前持有者: {info}\n"
                    "确认没有进程在跑（如异常中断）时，可手动删除该锁文件。"
                )
        raise BusyError(f"无法获取操作锁: {self.path}")

    def release(self) -> None:
        if self._held:
            try:
                self.path.unlink()
            except OSError:
                pass
            self._held = False

    def __enter__(self) -> "OperationLock":
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


class NumberedLock:
    """Small exclusive lock used to serialize network speed tests."""

    def __init__(self, home: Path, name: str = "speed", wait_seconds: float = 900.0):
        self.path = Path(home) / f"{name}.lock"
        self.wait_seconds = wait_seconds

    def __enter__(self) -> "NumberedLock":
        deadline = time.time() + self.wait_seconds
        while True:
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(f"pid={os.getpid()} at={now_iso()}\n")
                return self
            except FileExistsError:
                if time.time() > deadline:
                    raise TimeoutError("等待测速锁超时，请检查是否有残留的 speed.lock")
                time.sleep(0.25)

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass
