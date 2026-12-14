"""The watched stream stays tracked below the channel cap; a queued pick keeps its ranking.

(upstream 45831f90, 67cff154)
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.config.constants import State
from src.core.client import Twitch
from src.utils import AwaitableValue


class _Stop(Exception):
    pass


def _ch(cid, viewers):
    ch = MagicMock(id=cid, viewers=viewers, acl_based=False, banned=False, _login=f"c{cid}")
    ch.name = f"c{cid}"
    ch.__hash__ = lambda self: self.id
    ch.__eq__ = lambda self, other: self is other
    return ch


@pytest.mark.asyncio
@pytest.mark.parametrize("keepable", [True, False])
async def test_watched_channel_below_the_cap_stays_tracked(keepable):
    channels = [_ch(i, 1000 - i) for i in range(5)]
    watched = channels[-1]
    client = MagicMock()
    client._health_task = object()
    client.get_auth = AsyncMock(return_value=MagicMock(user_id=42))
    client.websocket.start = AsyncMock()
    client._irc_service.start = AsyncMock()
    client._watch_service.watch_loop = AsyncMock()
    client.daily_watch.run = AsyncMock()
    client._scheduler_service.run_scheduler = AsyncMock()
    client.watching_channel = AwaitableValue()
    client.watching_channel.set(watched)
    client.inventory = []
    client.wanted_games = ["game"]
    client.channels = {ch.id: ch for ch in channels}
    client.bulk_check_online = AsyncMock()
    client.settings.prefer_followed_channels = False
    client.settings.idle_use_followed = False
    client.settings.prefer_small_streamers = False
    client._channel_service.filter_banned_channels = AsyncMock(side_effect=lambda chs, **kw: list(chs))
    client._channel_service.get_priority.return_value = 0
    client.can_keep_watching.return_value = keepable
    client._state = State.CHANNELS_FETCH

    def change_state(state):
        if state is State.CHANNEL_SWITCH:
            raise _Stop

    client.change_state = change_state
    with patch("src.core.client.MAX_CHANNELS", 3), pytest.raises(_Stop):
        await Twitch._run(client)
    kept = [ch.id for ch in client.gui.channels.batch_update.call_args.args[0]]
    assert kept == ([0, 1, 4] if keepable else [0, 1, 2])


def test_queued_automatic_pick_ranks_small_streamer_updates():
    channel = SimpleNamespace(id=1)
    client = MagicMock()
    client._state = State.CHANNEL_SWITCH
    client._state_change = asyncio.Event()
    client._state_change.set()
    client.is_manual_mode.return_value = False
    client.settings.prefer_small_streamers = True
    client.channels = {1: channel}
    assert not Twitch.should_switch_on_channel_update(client, channel)
    client.settings.prefer_small_streamers = False
    assert Twitch.should_switch_on_channel_update(client, channel) is client.should_switch.return_value
