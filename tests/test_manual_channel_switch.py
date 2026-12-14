"""Automatic channel updates stay within the manual game (upstream faf7f271, e6c90ca3)."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from src.core.client import Twitch
from src.services.message_handlers import MessageHandlerService
from src.config.constants import State


def _twitch(watching):
    twitch = MagicMock()
    twitch._manual_target_game = "Game"
    twitch._manual_target_channel = watching
    twitch.is_manual_mode.return_value = True
    twitch.can_watch.return_value = True
    twitch.watching_channel.get_with_default.return_value = watching
    twitch.can_keep_watching = lambda ch: Twitch.can_keep_watching(twitch, ch)
    return twitch


def test_manual_mode_never_switches_to_another_game():
    watching = SimpleNamespace(game="Game")
    twitch = _twitch(watching)
    assert not Twitch.should_switch(twitch, SimpleNamespace(game="Other"))
    assert not Twitch.should_switch(twitch, SimpleNamespace(game="Game"))
    watching.game = "Other"  # the manual streamer changed games
    assert not Twitch.can_keep_watching(twitch, watching)
    assert Twitch.should_switch(twitch, SimpleNamespace(game="Game"))
    twitch._watch_service.should_switch.assert_not_called()


def test_live_failover_within_manual_game_updates_the_target():
    old = SimpleNamespace(game="Game", name="old")
    new = SimpleNamespace(game="Game", name="new")
    twitch = _twitch(old)
    Twitch.watch(twitch, new)
    twitch.enter_manual_mode.assert_called_once_with(new)
    twitch.enter_manual_mode.reset_mock()
    Twitch.watch(twitch, new, update_status=False)  # a silent relink is not a selection
    twitch.enter_manual_mode.assert_not_called()


def test_watched_manual_channel_changing_game_triggers_a_switch():
    channel = SimpleNamespace(game="Other", name="chan", display=MagicMock())
    twitch = _twitch(channel)
    twitch.watching_channel.get_with_default.return_value = channel
    handler = MessageHandlerService.__new__(MessageHandlerService)
    handler._twitch = twitch
    stream = SimpleNamespace(drops_enabled=True)
    handler.on_channel_update(channel, stream, stream)
    twitch.change_state.assert_called_once_with(State.CHANNEL_SWITCH)
