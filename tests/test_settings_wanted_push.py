import unittest
from unittest.mock import AsyncMock, MagicMock

from src.config.settings import Settings
from src.web.managers.settings import SettingsManager


class TestSettingsWantedPush(unittest.IsolatedAsyncioTestCase):
    def _make(self, **attrs):
        settings = MagicMock(spec=Settings)
        settings.games_to_watch = ["A", "B"]
        settings.preferred_games = []
        settings.auto_prioritize = False
        settings.reward_priority_enabled = False
        settings.make_predictions = False
        for k, v in attrs.items():
            setattr(settings, k, v)
        on_change, on_wanted = MagicMock(), MagicMock()
        manager = SettingsManager(
            AsyncMock(), settings, MagicMock(),
            on_change=on_change, on_wanted_change=on_wanted, reload_debounce_seconds=0,
        )
        return manager, on_change, on_wanted

    async def test_preferred_games_and_auto_prioritize_trigger_update(self):
        for data in ({"preferred_games": ["C"]}, {"auto_prioritize": True}):
            manager, on_change, _ = self._make()
            manager.update_settings(data)
            await manager._reload_debounce_task
            on_change.assert_called_once()

    async def test_reorder_only_pushes_wanted_without_reload(self):
        manager, on_change, on_wanted = self._make(auto_prioritize=True)
        manager.update_settings({"games_to_watch": ["B", "A"]})
        on_wanted.assert_called_once()
        self.assertIsNone(manager._reload_debounce_task)
        on_change.assert_not_called()
