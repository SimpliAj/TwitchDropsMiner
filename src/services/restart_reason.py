"""Remembers why the miner last restarted, so the dashboard can show it."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

from src.config.paths import DATA_DIR


logger = logging.getLogger("TwitchDrops")

LAST_RESTART_FILE = DATA_DIR / "last_restart.json"
UNEXPECTED = ("stall", "memory", "low_system_memory")
_STALL_MARKER = "Timeout (0:03:00)!"
_LOG_LINE = re.compile(r"^\d{4}-\d\d-\d\d", re.MULTILINE)
_TAIL_BYTES = 64 * 1024
_TITLES = {
    "stall": "Mining stalled; the miner was restarted",
    "memory": "Memory limit reached; the miner was restarted",
    "low_system_memory": "System memory nearly gone; the miner was restarted",
}


def record(reason: str, detail: str = "") -> None:
    """Write the reason just before the process restarts or exits."""
    try:
        LAST_RESTART_FILE.write_text(json.dumps({
            "at": datetime.now(timezone.utc).isoformat(), "reason": reason, "detail": detail,
        }))
    except OSError as e:
        logger.warning(f"Could not record restart reason: {e}")


def read() -> dict:
    try:
        data = json.loads(LAST_RESTART_FILE.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def record_stall_from_log(log_file: Path) -> bool:
    """The stall watchdog exits without running Python, so the next start looks for its dump:
    the last thing in the log is the marker plus thread stacks, with no dated log line after it."""
    try:
        with open(log_file, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - _TAIL_BYTES))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return False
    index = tail.rfind(_STALL_MARKER)
    if index < 0 or _LOG_LINE.search(tail, index):
        return False
    record("stall", "The event loop stood still for 3 minutes")
    return True


async def announce_unexpected(webhook_url: str) -> None:
    """One health message per unexpected restart."""
    data = read()
    if not webhook_url or data.get("reason") not in UNEXPECTED or data.get("announced"):
        return
    port = os.environ.get("TDM_PORT") or os.environ.get("PORT") or "8080"
    label = os.environ.get("TDM_LABEL") or f"port {port}"
    embed = {
        "title": f"⚠️ TDM {label}: {_TITLES[data['reason']]}",
        "description": data.get("detail") or "",
        "color": 0xE74C3C,
    }
    try:
        async with aiohttp.ClientSession() as session:
            await session.post(webhook_url, json={"embeds": [embed]}, timeout=aiohttp.ClientTimeout(total=10))
    except Exception as e:
        logger.debug(f"Restart alert webhook failed: {e}")
    with contextlib.suppress(OSError):
        LAST_RESTART_FILE.write_text(json.dumps({**data, "announced": True}))
