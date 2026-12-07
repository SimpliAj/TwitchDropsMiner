"""Channel points goals: notify once when a channel's balance reaches the goal."""

from __future__ import annotations

import asyncio
import re
from typing import TYPE_CHECKING, Any

from src.services.drop_history import send_notice


if TYPE_CHECKING:
    from src.core.client import Twitch


MAX_GOALS = 20
MAX_POINTS = 100_000_000
_CHANNEL = re.compile(r"[a-z0-9_]{1,25}")


def sanitize_goals(goals: Any) -> list[dict]:
    """Keeps the valid {channel, points, reached} goals, one per channel, at most MAX_GOALS."""
    result: list[dict] = []
    for goal in goals if isinstance(goals, list) else []:
        if not isinstance(goal, dict):
            continue
        channel = str(goal.get("channel", "")).strip().lower()
        points = goal.get("points")
        if (
            not _CHANNEL.fullmatch(channel)
            or isinstance(points, bool)
            or not isinstance(points, int)
            or not 1 <= points <= MAX_POINTS
            or any(g["channel"] == channel for g in result)
        ):
            continue
        result.append({"channel": channel, "points": points, "reached": bool(goal.get("reached"))})
    return result[:MAX_GOALS]


def check_goals(twitch: Twitch, channel: str, balance: int) -> list[dict]:
    """Marks the goals this balance reaches and announces each. Returns them."""
    channel = channel.lower()
    hit = [
        g for g in getattr(twitch.settings, "points_goals", [])
        if g["channel"] == channel and not g.get("reached") and balance >= g["points"]
    ]
    for goal in hit:
        goal["reached"] = True
        send_notice(twitch, f"🎯 {channel}: {balance:,} points — goal {goal['points']:,} reached")
    if hit:
        twitch.settings.save()
        manager = twitch.gui.settings
        asyncio.create_task(manager._broadcaster.emit("settings_updated", manager.get_settings()))
    return hit
