"""A stall switch needs fresh, unchanged Twitch progress for the same live drop (upstream #274)."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.config.constants import State
from src.services import watch_service
from src.services.drop_stall import DropStall
from src.services.watch_service import WatchService
from tests.test_uncredited_hold import _campaign


class _Chan:
    def __init__(self, twitch, cid, game, *, acl=False):
        self.id = cid
        self.name = self._login = f"chan{cid}"
        self.game = game
        self.online = True
        self.banned = False
        self.drops_enabled = True
        self.acl_based = acl
        self._stream = MagicMock(broadcast_id=cid * 100)
        self._twitch = twitch
        self.watch_ok = True

    async def send_watch(self):
        return self.watch_ok

    def _watch_current(self, stream):
        return self._twitch.watching_channel.get_with_default(None) is self and self._stream is stream


class _Watching:
    def __init__(self):
        self.value = None

    def get_with_default(self, default):
        return self.value if self.value is not None else default

    def set(self, value):
        self.value = value

    def clear(self):
        self.value = None

    async def get(self):
        return self.value


def _setup():
    campaign = _campaign()
    drop = campaign.timed_drops["drop"]
    twitch = campaign._twitch
    twitch.settings.mining_benefits = {"DIRECT_ENTITLEMENT": True}
    twitch.inventory = [campaign]
    twitch.wanted_games = [campaign.game]
    twitch._drops = {drop.id: drop}
    twitch._state = State.CHANNEL_SWITCH
    twitch._state_change = asyncio.Event()
    twitch.is_manual_mode.return_value = False
    twitch._channel_service.get_priority.return_value = 0
    twitch.watching_channel = _Watching()
    source = _Chan(twitch, 1, campaign.game)
    other = _Chan(twitch, 2, campaign.game)
    twitch.channels = {1: source, 2: other}
    service = WatchService(twitch)
    twitch._watch_service = service
    twitch.watch.side_effect = lambda ch, **kw: service.watch(ch, update_status=False)
    service.watch(source)
    return twitch, service, drop, source, other


def _poll(stall, channel, drop, minutes, until, step=60):
    for now in range(0, until + 1, step):
        if (picked := stall.alternative(channel, drop, minutes, float(now))) is not None:
            return now, picked
    return None


def test_flat_progress_switches_after_ten_minutes():
    _, service, drop, source, other = _setup()
    assert _poll(service.stall, source, drop, 10, 900) == (600, other)


@pytest.mark.parametrize("obstacle", ["manual", "picked", "pending", "no-alternative", "reward-claimed"])
def test_stall_respects_selection_and_eligibility(obstacle):
    twitch, service, drop, source, other = _setup()
    if obstacle == "manual":
        twitch.is_manual_mode.return_value = True
    elif obstacle == "picked":
        service.picked_channel_id = source.id
    elif obstacle == "pending":
        twitch._state_change.set()
    elif obstacle == "no-alternative":
        other.drops_enabled = False
    else:
        drop.is_claimed = True
    assert _poll(service.stall, source, drop, 10, 1200) is None


def test_gap_or_changed_minutes_restart_the_interval():
    _, service, drop, source, _ = _setup()
    stall = service.stall
    assert stall.alternative(source, drop, 10, 0.0) is None
    assert stall.alternative(source, drop, 10, 500.0) is None  # gap > MAX_GAP restarts
    assert stall.alternative(source, drop, 10, 1000.0) is None
    stall.websocket(source, drop, 11)  # a correction breaks the series
    assert stall.alternative(source, drop, 10, 1060.0) is None
    assert stall.alternative(source, drop, 10, 1060.0 + 540) is None


def test_trial_defers_return_and_rolls_back_after_failed_watches():
    twitch, service, drop, source, other = _setup()
    stall = service.stall
    assert _poll(stall, source, drop, 10, 900) == (600, other)
    service.watch(other)
    source.acl_based = True  # would normally win should_switch
    assert stall.defer_return(source, other, 700.0)
    assert stall.watch_result(other, False, 700.0) is None
    assert stall.watch_result(other, True, 710.0) is None  # success resets the count
    assert stall.watch_result(other, False, 720.0) is None
    assert stall.watch_result(other, False, 730.0) is None
    assert stall.watch_result(other, False, 740.0) is source
    assert not stall.defer_return(source, other, 750.0)
    assert stall._cooling(other, 750.0)


def test_stop_watching_clears_the_trial():
    _, service, drop, source, other = _setup()
    assert _poll(service.stall, source, drop, 10, 900) is not None
    service.stop_watching()
    assert service.stall._trial is None and not service.stall._until


@pytest.mark.asyncio
async def test_watch_loop_switches_on_flat_current_drop(monkeypatch):
    twitch, service, drop, source, other = _setup()
    twitch.gui.progress.minute_almost_done.return_value = True
    twitch.settings.claim_channel_points = False
    twitch._idle_channels_set = set()
    twitch._inventory_service.get_active_campaign.return_value = None
    twitch._irc_service.join = AsyncMock()
    reply = {"data": {"currentUser": {"dropCurrentSession": {"dropID": "drop", "currentMinutesWatched": 10}}}}
    twitch.gql_request = AsyncMock(return_value=reply)
    now = 0.0

    async def sleep(delay):
        nonlocal now
        now += max(delay, 10)
        if now > 900:
            raise asyncio.CancelledError

    monkeypatch.setattr(watch_service, "monotonic", lambda: now)
    service.watch_sleep = sleep
    with pytest.raises(asyncio.CancelledError):
        await service.watch_loop()
    assert twitch.watching_channel.value is other
    assert isinstance(service.stall, DropStall)
