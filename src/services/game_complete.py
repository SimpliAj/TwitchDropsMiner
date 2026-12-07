"""Announces once when a claim leaves a game with nothing more to watch for."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from src.services import drop_history


if TYPE_CHECKING:
    from src.core.client import Twitch
    from src.models.campaign import DropsCampaign


logger = logging.getLogger("TwitchDrops")
_STATE_FILE = "game_complete.json"


def watchable_drops(campaign: DropsCampaign) -> list:
    """Drops still worth watching for: not claimed, no subscription needed, not excluded."""
    return [
        d for d in campaign.drops
        if not d.is_claimed and d.required_subs <= 0 and not d.excluded
    ]


class GameCompleteNotifier:
    """Remembers announced game + campaign sets in memory and in the account data dir."""

    def __init__(self) -> None:
        self._announced: set[str] | None = None

    @staticmethod
    def _key(game_name: str, campaigns: list[DropsCampaign]) -> str:
        return game_name + "|" + ",".join(sorted(c.id for c in campaigns))

    def _load(self, path) -> set[str]:
        if self._announced is None:
            try:
                self._announced = set(json.loads(path.read_text()))
            except Exception:
                self._announced = set()
        return self._announced

    def check(self, twitch: Twitch, campaign: DropsCampaign) -> bool:
        """Call after a claim. True when the announcement went out."""
        if not getattr(twitch.settings, "notify_game_complete", True):
            return False
        campaigns = [c for c in twitch.inventory if c.game == campaign.game and c.active and not c.ignored]
        if campaign not in campaigns:
            campaigns.append(campaign)
        if any(watchable_drops(c) for c in campaigns):
            return False
        path = drop_history._account_data_dir() / _STATE_FILE
        announced = self._load(path)
        key = self._key(campaign.game.name, campaigns)
        if key in announced:
            return False
        announced.add(key)
        try:
            drop_history._write_atomic(path, json.dumps(sorted(announced)))
        except Exception as e:
            logger.warning(f"Could not save game-complete state: {e}")
        claimed = sum(c.claimed_drops for c in campaigns)
        drop_history.send_notice(
            twitch,
            f"✅ {campaign.game.name}: all watchable drops claimed ({claimed} across its active campaigns)",
        )
        return True


game_complete = GameCompleteNotifier()
