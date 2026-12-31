"""
Persistent rotating runtime log for JARVIS Tactical Clean HUD.
Writes timestamped events to logs/hud_runtime.log and keeps an in-memory ring buffer
for instant inspection via GET /api/logs/runtime and the HUD Log drawer.
100% original MIT-licensed code (Python stdlib only).
"""
from __future__ import annotations

import logging
import threading
import traceback
from collections import deque
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg

_LOCK = threading.Lock()
_RECENT: deque[dict[str, str]] = deque(maxlen=200)
_LOGGER: logging.Logger | None = None
_LOG_PATH: Path = cfg.LOGS_DIR / "hud_runtime.log"


def get_log_path() -> Path:
    return cfg.LOGS_DIR / "hud_runtime.log"


def _ensure_logger() -> logging.Logger:
    global _LOGGER, _LOG_PATH
    log_path = get_log_path()
    with _LOCK:
        if _LOGGER is not None and _LOG_PATH == log_path:
            return _LOGGER
        logger = logging.getLogger("jarvis.runtime")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        for h in list(logger.handlers):
            logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                str(log_path),
                maxBytes=512 * 1024,
                backupCount=2,
                encoding="utf-8",
            )
            handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
            logger.addHandler(handler)
        except Exception:
            pass
        _LOG_PATH = log_path
        _LOGGER = logger
        return logger


def log_event(category: str, message: str, level: str = "INFO") -> None:
    lvl = str(level or "INFO").strip().upper()
    if lvl not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
        lvl = "INFO"
    cat = str(category or "hud").strip().lower()
    msg = str(message or "").replace("\r", " ").replace("\n", " | ").strip()[:1200]
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = {"ts": ts, "level": lvl, "category": cat, "message": msg}
    with _LOCK:
        _RECENT.appendleft(entry)
    logger = _ensure_logger()
    line = f"[{cat}] {msg}"
    try:
        logger.log(getattr(logging, lvl, logging.INFO), line)
    except Exception:
        pass


def log_exception(category: str, message: str, exc: BaseException) -> None:
    tb_tail = ""
    try:
        lines = traceback.format_exception(type(exc), exc, exc.__traceback__)
        tb_tail = " | ".join(ln.strip() for ln in lines[-3:] if ln.strip())
    except Exception:
        tb_tail = f"{type(exc).__name__}: {exc}"
    log_event(category, f"{message} :: {type(exc).__name__}: {exc} ({tb_tail[:360]})", level="ERROR")


def get_recent_logs(limit: int = 100) -> list[dict[str, str]]:
    lim = max(1, min(200, int(limit or 100)))
    with _LOCK:
        return list(_RECENT)[:lim]


def close_logger() -> None:
    """Close and detach rotating file handlers (used on shutdown and temp-dir tests)."""
    global _LOGGER
    with _LOCK:
        if _LOGGER is None:
            return
        for h in list(_LOGGER.handlers):
            _LOGGER.removeHandler(h)
            try:
                h.flush()
                h.close()
            except Exception:
                pass
        _LOGGER = None


def read_log_tail(lines: int = 120) -> list[str]:
    lim = max(1, min(500, int(lines or 120)))
    log_path = get_log_path()
    if not log_path.is_file():
        return []
    try:
        raw = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return raw[-lim:]
    except Exception:
        return []
