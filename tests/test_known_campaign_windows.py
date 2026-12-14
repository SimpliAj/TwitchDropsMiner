"""Game selection is recalculated at known campaign and drop windows (upstream b7108079, bb46c398)."""

import asyncio
from collections import deque
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from src.config.constants import MINING_LOOKAHEAD, State
from src.services.maintenance import MaintenanceService
from tests.test_uncredited_hold import _campaign


def test_future_start_triggers_one_lookahead_before_it():
    campaign = _campaign()
    start = datetime.now(timezone.utc) + timedelta(hours=3)
    campaign.starts_at = start
    drop = campaign.timed_drops["drop"]
    drop.starts_at = start
    triggers = campaign.time_triggers
    assert start in triggers and start - MINING_LOOKAHEAD + timedelta.resolution in triggers
    assert not campaign.can_earn_within(start - MINING_LOOKAHEAD)


def test_claimed_or_closed_windows_have_no_triggers():
    campaign = _campaign()
    drop = campaign.timed_drops["drop"]
    assert campaign.ends_at in campaign.time_triggers
    drop.is_claimed = True
    assert campaign.time_triggers == set()
    drop.is_claimed = False
    drop.ends_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    assert campaign.time_triggers == set()


@pytest.mark.asyncio
@pytest.mark.parametrize("state", [State.CHANNEL_SWITCH, State.PAUSED])
async def test_elapsed_trigger_requests_games_update_unless_paused(state):
    twitch = MagicMock()
    twitch.settings.minimum_refresh_interval_minutes = 60
    twitch._state = state
    now = datetime.now(timezone.utc)
    twitch._mnt_triggers = deque([now - timedelta(seconds=2), now - timedelta(seconds=1), now + timedelta(minutes=5)])
    sleeps = []

    async def sleep(delay):
        sleeps.append(delay)
        raise asyncio.CancelledError

    with patch("src.services.maintenance.asyncio.sleep", sleep), pytest.raises(asyncio.CancelledError):
        await MaintenanceService.run_maintenance_task.__wrapped__(MaintenanceService(twitch))
    assert len(twitch._mnt_triggers) == 1 and 0 < sleeps[0] <= 300
    if state is State.PAUSED:
        twitch.change_state.assert_not_called()
    else:
        twitch.change_state.assert_called_once_with(State.GAMES_UPDATE)
