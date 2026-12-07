import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.services import drop_history, memory_guard, restart_reason
from src.services.game_complete import GameCompleteNotifier, watchable_drops
from src.services.points_goals import MAX_GOALS, check_goals, sanitize_goals


# ---- game complete ----

def _drop(claimed=False, subs=0, excluded=False):
    return SimpleNamespace(is_claimed=claimed, required_subs=subs, excluded=excluded)


GAME = SimpleNamespace(name="G")


def _campaign(cid, drops, game=GAME):
    return SimpleNamespace(
        id=cid, game=game, active=True, ignored=False, drops=drops,
        claimed_drops=sum(d.is_claimed for d in drops),
    )


@pytest.fixture
def notices(tmp_path):
    with patch.object(drop_history, "_account_data_dir", return_value=tmp_path), \
         patch.object(drop_history, "send_notice") as send:
        yield send


def _twitch(*campaigns, enabled=True):
    return SimpleNamespace(inventory=list(campaigns), settings=SimpleNamespace(notify_game_complete=enabled))


def test_watchable_ignores_claimed_sub_only_and_excluded():
    c = _campaign("a", [_drop(claimed=True), _drop(subs=1), _drop(excluded=True)])
    assert watchable_drops(c) == []
    assert len(watchable_drops(_campaign("b", [_drop()]))) == 1


def test_announces_once_when_only_sub_only_remains(notices):
    done = _campaign("a", [_drop(claimed=True), _drop(subs=1)])
    twitch = _twitch(done)
    notifier = GameCompleteNotifier()
    assert notifier.check(twitch, done)
    assert not notifier.check(twitch, done)
    assert not GameCompleteNotifier().check(twitch, done)  # restart: remembered on disk
    notices.assert_called_once()
    assert "G: all watchable drops claimed (1 across" in notices.call_args.args[1]


def test_no_announcement_while_another_campaign_has_drops(notices):
    done = _campaign("a", [_drop(claimed=True)])
    twitch = _twitch(done, _campaign("b", [_drop()]))
    assert not GameCompleteNotifier().check(twitch, done)
    notices.assert_not_called()


def test_new_campaign_set_announces_again(notices):
    first = _campaign("a", [_drop(claimed=True)])
    notifier = GameCompleteNotifier()
    assert notifier.check(_twitch(first), first)
    second = _campaign("b", [_drop(claimed=True)])
    assert notifier.check(_twitch(first, second), second)


def test_toggle_off(notices):
    done = _campaign("a", [_drop(claimed=True)])
    assert not GameCompleteNotifier().check(_twitch(done, enabled=False), done)


# ---- points goals ----

def test_sanitize_goals_validates():
    goals = sanitize_goals([
        {"channel": "Streamer", "points": 500},
        {"channel": "streamer", "points": 600},  # duplicate channel
        {"channel": "bad name!", "points": 5},
        {"channel": "ok", "points": 0},
        {"channel": "ok", "points": 100_000_001},
        {"channel": "ok", "points": True},
        {"channel": "a" * 26, "points": 5},
        {"channel": "max", "points": 100_000_000, "reached": 1},
        "junk",
    ])
    assert goals == [
        {"channel": "streamer", "points": 500, "reached": False},
        {"channel": "max", "points": 100_000_000, "reached": True},
    ]
    assert sanitize_goals("nope") == []
    assert len(sanitize_goals([{"channel": f"c{i}", "points": 1} for i in range(40)])) == MAX_GOALS


@pytest.mark.asyncio
async def test_goal_notifies_once():
    twitch = MagicMock()
    twitch.gui.settings._broadcaster.emit = AsyncMock()
    twitch.settings.points_goals = [{"channel": "abc", "points": 1000, "reached": False}]
    with patch("src.services.points_goals.send_notice") as send:
        assert check_goals(twitch, "abc", 999) == []
        assert len(check_goals(twitch, "ABC", 1000)) == 1
        assert check_goals(twitch, "abc", 5000) == []
        send.assert_called_once()
        assert "abc: 1,000 points" in send.call_args.args[1]
    assert twitch.settings.points_goals[0]["reached"] is True
    twitch.settings.save.assert_called_once()


# ---- restart reason ----

def test_record_and_read():
    restart_reason.record("manual", "x")
    data = restart_reason.read()
    assert data["reason"] == "manual" and data["detail"] == "x" and data["at"]


@pytest.mark.asyncio
async def test_memory_guard_writes_reason_before_restart():
    total = 4 * 1024**3
    seen = {}
    restart = MagicMock(side_effect=lambda: seen.update(restart_reason.read()))
    readings = iter([(2100 * 1024**2, total)])
    with patch.object(memory_guard, "CHECK_INTERVAL", 0), patch.object(memory_guard.tracemalloc, "start"), \
         patch.object(memory_guard.tracemalloc, "take_snapshot"):
        await memory_guard.run(restart, read=lambda: next(readings), available=lambda: total)
    assert seen["reason"] == "memory"


@pytest.mark.asyncio
async def test_low_system_memory_reason():
    total = 905 * 1024**2
    restart = MagicMock()
    with patch.object(memory_guard, "CHECK_INTERVAL", 0), patch.object(memory_guard.tracemalloc, "start"):
        await memory_guard.run(restart, read=lambda: (200 * 1024**2, total), available=lambda: 40 * 1024**2)
    assert restart_reason.read()["reason"] == "low_system_memory"


def test_stall_detected_from_log_tail(tmp_path):
    log = tmp_path / "TDM.log"
    log.write_text(
        "2026-12-01 10:00:00 INFO fine\nTimeout (0:03:00)!\nThread 0x1 (most recent call first):\n  File x\n"
    )
    assert restart_reason.record_stall_from_log(log)
    assert restart_reason.read()["reason"] == "stall"


def test_stall_not_detected_when_the_log_went_on(tmp_path):
    log = tmp_path / "TDM.log"
    log.write_text("Timeout (0:03:00)!\nThread 0x1\n2026-12-01 10:05:00 INFO started again\n")
    assert not restart_reason.record_stall_from_log(log)
    assert not restart_reason.record_stall_from_log(tmp_path / "missing.log")
    assert restart_reason.read() == {}


@pytest.mark.asyncio
async def test_unexpected_restart_announced_once():
    restart_reason.record("memory", "900 MB")
    post = AsyncMock()
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=MagicMock(post=post))
    session.__aexit__ = AsyncMock(return_value=False)
    with patch.object(restart_reason.aiohttp, "ClientSession", return_value=session):
        await restart_reason.announce_unexpected("https://hook")
        await restart_reason.announce_unexpected("https://hook")
    post.assert_awaited_once()
    restart_reason.record("manual")
    with patch.object(restart_reason.aiohttp, "ClientSession", return_value=session):
        await restart_reason.announce_unexpected("https://hook")
    post.assert_awaited_once()
