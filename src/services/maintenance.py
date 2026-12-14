"""
Maintenance service for periodic inventory reloads and cleanup triggers.

This service manages scheduled tasks that trigger inventory fetches and channel cleanups
based on campaign timing (starts/ends) and hourly reload cycles.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from src.config import CALL, State
from src.utils import task_wrapper


if TYPE_CHECKING:
    from src.core.client import Twitch


logger = logging.getLogger("TwitchDrops")


class MaintenanceService:
    """
    Service responsible for periodic maintenance tasks.

    Handles:
    - Hourly inventory reloads
    - Campaign-triggered game list updates (when drops start/end, or start within the lookahead)
    - Task scheduling based on time triggers
    """

    def __init__(self, twitch: Twitch) -> None:
        """
        Initialize the maintenance service.

        Args:
            twitch: The Twitch client instance
        """
        self._twitch = twitch

    @task_wrapper(critical=True)
    async def run_maintenance_task(self, retry_after: timedelta | None = None) -> None:
        """
        Execute the maintenance task loop.

        This task monitors campaign time triggers for game updates and performs
        periodic inventory reloads approximately every 60 minutes. The task
        exits after each reload cycle and is restarted by fetch_inventory.

        The maintenance logic:
        1. Wait until the next trigger (either a campaign time trigger or next hour)
        2. If the trigger is a campaign timing change, recalculate the wanted games
        3. After reaching the next hour boundary, request inventory reload
        """
        now = datetime.now(timezone.utc)
        next_period = now + (
            retry_after
            or timedelta(minutes=self._twitch.settings.minimum_refresh_interval_minutes)
        )

        triggers = self._twitch._mnt_triggers
        while True:
            now = datetime.now(timezone.utc)
            if now >= next_period:
                break
            # Consume only elapsed events: an early wake leaves the next boundary intact,
            # and a delayed wake needs only one recalculation.
            if triggers and triggers[0] <= now:
                while triggers and triggers[0] <= now:
                    triggers.popleft()
                if self._twitch._state not in (State.PAUSED, State.EXIT):
                    logger.log(CALL, "Maintenance task requests a games update")
                    self._twitch.change_state(State.GAMES_UPDATE)
                continue
            next_trigger = min(next_period, triggers[0]) if triggers else next_period
            trigger_type = "Reload" if next_trigger == next_period else "Games update"
            logger.log(
                CALL,
                (
                    "Maintenance task waiting until: "
                    f"{next_trigger.astimezone().strftime('%X')} ({trigger_type})"
                ),
            )

            await asyncio.sleep((next_trigger - now).total_seconds())

        # this triggers a restart of this task every (up to) <timedelta> minutes
        logger.log(CALL, "Maintenance task requests a reload")
        self._twitch.change_state(State.INVENTORY_FETCH)
