"""A failed inventory fetch keeps the miner running and schedules a short retry."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

pytestmark = pytest.mark.asyncio

from src.config.constants import State
from src.core.client import Twitch
from src.exceptions import GQLException
from src.services.inventory_service import INVENTORY_RETRY_DELAY, InventoryService


class _Stop(Exception):
    pass


@pytest.mark.parametrize(("loaded", "expected"), [(False, State.IDLE), (True, State.GAMES_UPDATE)])
async def test_failed_fetch_goes_idle_or_keeps_the_loaded_inventory(loaded, expected):
    client = MagicMock()
    client._health_task = object()
    client.get_auth = AsyncMock(return_value=MagicMock(user_id=42))
    client.websocket.start = AsyncMock()
    client._irc_service.start = AsyncMock()
    client._watch_service.watch_loop = AsyncMock()
    client.daily_watch.run = AsyncMock()
    client._scheduler_service.run_scheduler = AsyncMock()
    client.settings.idle_use_followed = False
    client.fetch_inventory = AsyncMock(side_effect=GQLException("service error"))
    client._inventory_loaded = loaded
    client._state = State.INVENTORY_FETCH
    seen = []

    def change_state(state):
        seen.append(state)
        if len(seen) > 1:
            raise _Stop

    client.change_state = change_state
    with pytest.raises(_Stop):
        await Twitch._run(client)
    assert seen[1] is expected
    assert client._inventory_loaded is loaded


async def test_failed_fetch_schedules_the_retry_backoff():
    twitch = MagicMock()
    twitch.settings.minimum_refresh_interval_minutes = 60
    twitch._mnt_task = None
    twitch._maintenance_service.run_maintenance_task = MagicMock(side_effect=lambda _delay: asyncio.sleep(0))
    service = InventoryService(twitch)
    service._fetch_inventory = AsyncMock(side_effect=GQLException("service error"))
    for strikes, delay in [(1, INVENTORY_RETRY_DELAY), (2, INVENTORY_RETRY_DELAY * 2)]:
        with pytest.raises(GQLException):
            await service.fetch_inventory()
        twitch._maintenance_service.run_maintenance_task.assert_called_with(delay)
        assert service._failed_fetches == strikes
    assert delay < timedelta(minutes=60)
