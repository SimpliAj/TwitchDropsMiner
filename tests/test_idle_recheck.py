from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.config import IDLE_RECHECK_INTERVAL, State
from src.core import client as client_module
from src.core.client import Twitch
from src.web.managers.settings import SettingsManager


def _twitch(state=State.IDLE, loaded=True, **settings):
    t = object.__new__(Twitch)
    t._state, t._inventory_loaded = state, loaded
    t._idle_recheck, t._idle_wait_since = False, None
    t._state_change = MagicMock()
    t.wanted_games = []
    t.settings = SimpleNamespace(**{"idle_channels": [], "idle_use_followed": False, **settings})
    return t


@pytest.mark.parametrize(
    "state,loaded,expect",
    [(State.IDLE, True, True), (State.IDLE, False, False), (State.CHANNEL_SWITCH, True, False)],
)
def test_refresh_idle_watch_only_when_idle_and_loaded(state, loaded, expect):
    t = _twitch(state, loaded)
    t.refresh_idle_watch()
    assert t._state_change.set.called is expect
    assert t._state is (State.IDLE if state is State.IDLE else state)


def test_recheck_keeps_hourly_fallback(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(client_module, "monotonic", lambda: now[0])
    t = _twitch(idle_channels=["a"])
    step = IDLE_RECHECK_INTERVAL.total_seconds()
    timeout, remaining, wait = t._idle_wait_budget()
    assert (timeout, remaining, wait) == (3600, 3600, step)
    t._idle_recheck = True  # what the client sets when waking for a re-check
    now[0] += step
    assert t._idle_wait_budget() == (3600, 3600 - step, step)
    now[0] += 3600 - 2 * step + 10  # the last re-check lands right before the fallback
    t._idle_recheck = True
    _, remaining, wait = t._idle_wait_budget()
    assert wait == remaining < step  # final wait: falls through to the hourly fetch
    t._idle_recheck = False  # woken by something else: window restarts
    assert t._idle_wait_budget()[1] == 3600


def test_no_recheck_without_idle_config():
    t = _twitch()
    _, remaining, wait = t._idle_wait_budget()
    assert wait == remaining == 3600


def test_no_channel_backoff_unchanged():
    t = _twitch(idle_channels=["a"])
    t.wanted_games, t._no_channel_streak = [object()], 2
    assert t._idle_wait_budget()[0] == 240


@pytest.mark.asyncio
@pytest.mark.parametrize("key,value", [("idle_channels", ["x"]), ("idle_use_followed", True), ("idle_parallel", False)])
async def test_idle_setting_change_triggers_callback(key, value):
    settings = MagicMock(idle_channels=[], idle_use_followed=False, idle_parallel=True, make_predictions=False)
    cb, on_change = MagicMock(), MagicMock()
    mgr = SettingsManager(AsyncMock(), settings, MagicMock(), on_change=on_change,
                          on_idle_settings_change=cb, reload_debounce_seconds=0)
    mgr.update_settings({key: value})
    cb.assert_called_once()
    cb.reset_mock()
    mgr.update_settings({key: value})  # unchanged
    cb.assert_not_called()
