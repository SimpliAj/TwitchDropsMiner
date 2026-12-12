import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.config import State
from src.web import app as app_module


def _setup(monkeypatch, state):
    twitch = SimpleNamespace(
        _state=state,
        _fetch_idle_channel_by_login=AsyncMock(return_value=SimpleNamespace(name="Idle")),
        gui=MagicMock(),
        watch=MagicMock(),
    )
    gui = SimpleNamespace(status=SimpleNamespace(get=lambda: "watching: x"))
    monkeypatch.setattr(app_module, "twitch_client", twitch)
    monkeypatch.setattr(app_module, "gui_manager", gui)
    monkeypatch.setattr(app_module, "_load_web_config", lambda: {"last_mode": "idle_watch", "last_idle_channel": "idle"})
    monkeypatch.setattr(app_module.asyncio, "sleep", AsyncMock())
    return twitch


@pytest.mark.parametrize("state", [State.CHANNEL_SWITCH, State.PAUSED, State.INVENTORY_FETCH])
def test_resume_endpoint_does_not_interrupt_mining(monkeypatch, state):
    twitch = _setup(monkeypatch, state)
    assert asyncio.run(app_module.idle_watch_resume()) == {"resumed": False, "reason": "mining"}
    twitch.watch.assert_not_called()
    twitch.gui.clear_drop.assert_not_called()


@pytest.mark.parametrize("state", [State.CHANNEL_SWITCH, State.PAUSED])
def test_auto_resume_does_not_interrupt_mining(monkeypatch, state):
    twitch = _setup(monkeypatch, state)
    asyncio.run(app_module._auto_resume_mode())
    twitch.watch.assert_not_called()


def test_resume_when_idle(monkeypatch):
    twitch = _setup(monkeypatch, State.IDLE)
    assert asyncio.run(app_module.idle_watch_resume())["resumed"] is True
    twitch.watch.assert_called_once()
    twitch.watch.reset_mock()
    asyncio.run(app_module._auto_resume_mode())
    twitch.watch.assert_called_once()
