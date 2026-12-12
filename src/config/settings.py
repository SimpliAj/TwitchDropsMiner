from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, TypedDict

from yarl import URL

from src.config import DEFAULT_LANG, SETTINGS_PATH
from src.utils import json_load, json_save


logger = logging.getLogger("TwitchDrops")


class InventoryFilters(TypedDict):
    game_name_search: list[str]
    show_active: bool
    show_benefit_badge: bool
    show_benefit_emote: bool
    show_benefit_item: bool
    show_benefit_other: bool
    show_expired: bool
    show_finished: bool
    show_linked: bool
    show_not_linked: bool
    show_sub_drops: bool
    show_ignored: bool
    show_upcoming: bool


class AutoClaimSettings(TypedDict):
    enabled: bool
    games: dict[str, bool]
    campaigns: dict[str, bool]


DEFAULT_AUTO_CLAIM: AutoClaimSettings = {"enabled": True, "games": {}, "campaigns": {}}


class AutoClaimPolicy:
    """Resolve claim preferences: a campaign override beats a game override beats the global default."""

    @staticmethod
    def merge(update: Any, current: AutoClaimSettings = DEFAULT_AUTO_CLAIM) -> AutoClaimSettings:
        """Apply a sparse update (None clears an override) to a copy of current."""
        if not isinstance(update, dict) or set(update) - {"enabled", "games", "campaigns"}:
            raise ValueError("Invalid auto-claim settings")
        enabled = update.get("enabled")
        if enabled is None:
            enabled = current["enabled"]
        if not isinstance(enabled, bool):
            raise ValueError("Invalid auto-claim setting")
        merged: AutoClaimSettings = {"enabled": enabled, "games": {}, "campaigns": {}}
        for scope in ("games", "campaigns"):
            overrides = update.get(scope, {})
            if not isinstance(overrides, dict):
                raise ValueError("Invalid auto-claim overrides")
            merged[scope] = dict(current[scope])
            for identifier, value in overrides.items():
                if not isinstance(identifier, str) or not identifier.strip():
                    raise ValueError("Invalid auto-claim override ID")
                if value is None:
                    merged[scope].pop(identifier, None)
                elif isinstance(value, bool):
                    merged[scope][identifier] = value
                else:
                    raise ValueError("Invalid auto-claim override")
        return merged

    @staticmethod
    def enabled_for(settings: AutoClaimSettings, game_id: int | str, campaign_id: str) -> bool:
        return settings["campaigns"].get(
            campaign_id, settings["games"].get(str(game_id), settings["enabled"])
        )


default_settings = {
    "auto_claim": DEFAULT_AUTO_CLAIM,
    "connection_quality": 1,
    "dark_mode": False,
    "games_to_watch": [],
    "language": DEFAULT_LANG,
    "inventory_list_view": False,
    "inventory_sort": "default",
    "allow_unknown_link": False,
    "prefer_small_streamers": False,
    "prefer_followed_channels": False,
    "inventory_filters": {
        "game_name_search": [],
        "show_active": False,
        "show_benefit_badge": True,
        "show_benefit_emote": True,
        "show_benefit_item": True,
        "show_benefit_other": True,
        "show_expired": False,
        "show_finished": False,
        "show_sub_drops": False,
        "show_ignored": True,
        "show_linked": False,
        "show_not_linked": False,
        "show_upcoming": True,
    },
    "minimum_refresh_interval_minutes": 30,
    "mining_benefits": {
        "BADGE": True,
        "DIRECT_ENTITLEMENT": True,
        "EMOTE": True,
        "UNKNOWN": True,
    },
    "proxy": "",
    "integrity_helper_url": "",
    "integrity_helper_key": "",
    "claim_channel_points": True,
    "idle_channels": [],
    "idle_parallel": True,
    "idle_use_followed": False,
    "preferred_games": [],
    "daily_watch_games": [],
    "daily_watch_minutes": 60,
    "priority_list_only": True,
    "badges_any_game": False,
    "reward_priority_enabled": False,
    "reward_priority": ["DIRECT_ENTITLEMENT", "BADGE", "EMOTE", "UNKNOWN"],
    "scheduler_enabled": False,
    "scheduler_start": "22:00",
    "scheduler_stop": "08:00",
    "discord_webhook_drops": "",
    "discord_webhook_points": "",
    "drop_name_blacklist": [],
    "blacklisted_drop_ids": [],
    "ignored_campaign_ids": [],
    "auto_prioritize": False,
    "auto_add_linked": False,
    "auto_add_excluded_games": [],
    "tab_counter_enabled": True,
    "claim_moments": True,
    "irc_chat_presence": True,
    "discord_webhook_mentions": "",
    "discord_webhook_health": "",
    "irc_mention_notify": True,
    "notify_game_complete": True,
    "points_goals": [],
    "make_predictions": False,
    "bet_strategy": "SMART",
    "bet_percentage": 5,
    "bet_max_points": 5000,
    "bet_minimum_points": 1000,
    "bet_percentage_gap": 20,
    "bet_delay_seconds": 30,
    "prediction_channels": [],
    "channel_strategies": {},
}


@dataclass
class Settings:
    auto_claim: AutoClaimSettings
    connection_quality: int
    dark_mode: bool
    games_to_watch: list[str]
    language: str
    inventory_list_view: bool
    inventory_sort: str
    allow_unknown_link: bool
    prefer_small_streamers: bool
    prefer_followed_channels: bool
    inventory_filters: InventoryFilters
    minimum_refresh_interval_minutes: int
    mining_benefits: dict[str, bool]
    proxy: str
    integrity_helper_url: str
    integrity_helper_key: str
    claim_channel_points: bool
    idle_channels: list[str]
    idle_parallel: bool
    idle_use_followed: bool
    preferred_games: list[str]
    daily_watch_games: list[str]
    daily_watch_minutes: int
    priority_list_only: bool
    badges_any_game: bool
    reward_priority_enabled: bool
    reward_priority: list[str]
    scheduler_enabled: bool
    scheduler_start: str
    scheduler_stop: str
    discord_webhook_drops: str
    discord_webhook_points: str
    drop_name_blacklist: list[str]
    blacklisted_drop_ids: list[str]
    ignored_campaign_ids: list[str]
    auto_prioritize: bool
    auto_add_linked: bool
    auto_add_excluded_games: list[str]
    tab_counter_enabled: bool
    claim_moments: bool
    irc_chat_presence: bool
    discord_webhook_mentions: str
    discord_webhook_health: str
    irc_mention_notify: bool
    notify_game_complete: bool
    points_goals: list[dict]
    make_predictions: bool
    bet_strategy: str
    bet_percentage: int
    bet_max_points: int
    bet_minimum_points: int
    bet_percentage_gap: int
    bet_delay_seconds: int
    prediction_channels: list[str]
    channel_strategies: dict[str, str]

    def __init__(self):
        self.load()

    def load(self):
        # TODO: remvoe customized serde in the future
        settings = json_load(SETTINGS_PATH, default_settings, merge=True)
        try:
            settings["auto_claim"] = AutoClaimPolicy.merge(settings["auto_claim"])
        except ValueError:
            logger.warning("Invalid auto_claim in settings.json. Using the default.")
            settings["auto_claim"] = AutoClaimPolicy.merge({})
        for key, value in settings.items():
            if value is URL:
                setattr(self, key, str(value))
            else:
                setattr(self, key, value)
        # a hand-edited 0 refresh interval reloads the inventory nonstop
        for key, (low, high) in {"connection_quality": (1, 6), "minimum_refresh_interval_minutes": (1, 1440)}.items():
            value = getattr(self, key)
            if not isinstance(value, int) or isinstance(value, bool):
                value = default_settings[key]
            setattr(self, key, min(high, max(low, value)))

    def save(self) -> None:
        json_save(SETTINGS_PATH, vars(self), sort=True)
