"""Global, game and campaign auto-claim controls (manual mode keeps finished drops for the user)."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError

from src.config.constants import State
from src.config.settings import AutoClaimPolicy, Settings
from src.core.client import Twitch
from src.models.campaign import DropsCampaign
from src.services.message_handlers import MessageHandlerService
from src.web.app import SettingsUpdate
from src.web.managers.inventory import InventoryManager
from src.web.managers.settings import SettingsManager

CLAIMED = {"data": {"claimDropRewards": {"status": "ELIGIBLE_FOR_ALL"}}}


def _drop_data(drop_id, *, minutes=0, pre=(), claim_id=None):
    now = datetime.now(timezone.utc)
    return {
        "id": drop_id,
        "name": drop_id,
        "benefitEdges": [{"benefit": {
            "id": f"b-{drop_id}", "name": f"B {drop_id}", "distributionType": "DIRECT_ENTITLEMENT",
            "imageAssetURL": "http://img",
        }}],
        "startAt": (now - timedelta(hours=1)).isoformat(),
        "endAt": (now + timedelta(days=1)).isoformat(),
        "requiredMinutesWatched": 30,
        "preconditionDrops": [{"id": p} for p in pre],
        "self": {"currentMinutesWatched": minutes, "isClaimed": False, "dropInstanceID": claim_id},
    }


def _campaign(drops, auto_claim=None):
    now = datetime.now(timezone.utc)
    twitch = MagicMock()
    twitch.settings.blacklisted_drop_ids = []
    twitch.settings.drop_name_blacklist = []
    twitch.settings.ignored_campaign_ids = []
    twitch.settings.auto_add_excluded_games = []
    twitch.settings.mining_benefits = {"DIRECT_ENTITLEMENT": True}
    twitch.settings.auto_claim = auto_claim or AutoClaimPolicy.merge({"enabled": False})
    twitch.gql_request = AsyncMock(return_value=CLAIMED)
    twitch.get_auth = AsyncMock(return_value=MagicMock(user_id=7))
    twitch._message_handler_service._send_discord_webhook = AsyncMock()
    data = {
        "id": "camp",
        "name": "Camp",
        "game": {"id": "1", "name": "Game", "displayName": "Game",
                 "boxArtURL": "https://example.test/{width}x{height}.jpg"},
        "self": {"isAccountConnected": True},
        "accountLinkURL": "https://example.test/link",
        "startAt": (now - timedelta(hours=1)).isoformat(),
        "endAt": (now + timedelta(days=1)).isoformat(),
        "status": "ACTIVE",
        "allow": {"channels": [], "isEnabled": True},
        "timeBasedDrops": drops,
    }
    return DropsCampaign(twitch, data, {})


def test_campaign_override_beats_game_beats_global():
    policy = AutoClaimPolicy.merge({"enabled": False, "games": {"1": True}, "campaigns": {"c": False}})
    assert AutoClaimPolicy.enabled_for(policy, 1, "other") is True
    assert AutoClaimPolicy.enabled_for(policy, 1, "c") is False
    assert AutoClaimPolicy.enabled_for(policy, 2, "other") is False


def test_sparse_update_sets_and_clears_overrides_without_touching_the_original():
    current = AutoClaimPolicy.merge({"games": {"1": False}})
    merged = AutoClaimPolicy.merge({"enabled": False, "games": {"1": None}, "campaigns": {"c": True}}, current)
    assert merged == {"enabled": False, "games": {}, "campaigns": {"c": True}}
    assert current == {"enabled": True, "games": {"1": False}, "campaigns": {}}


@pytest.mark.parametrize("update", [
    {"enabled": "no"}, {"unknown": 1}, {"games": []}, {"games": {" ": True}}, {"campaigns": {"c": 1}},
])
def test_merge_rejects_invalid_policy(update):
    with pytest.raises(ValueError):
        AutoClaimPolicy.merge(update)


@pytest.mark.parametrize("update", [
    {"enabled": "false"}, {"enabled": 1}, {"unknown": True}, {"games": {"": True}},
    {"games": {"1": "yes"}}, {"campaigns": {"c": 0}}, {"games": [True]},
])
def test_api_rejects_invalid_auto_claim_types(update):
    with pytest.raises(ValidationError):
        SettingsUpdate(auto_claim=update)


def test_api_accepts_sparse_update():
    update = SettingsUpdate(auto_claim={"games": {"1": None}, "campaigns": {"c": False}})
    assert update.dict(exclude_unset=True) == {"auto_claim": {"games": {"1": None}, "campaigns": {"c": False}}}


@pytest.fixture
def settings_path(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setattr("src.config.settings.SETTINGS_PATH", path)
    return path


def test_old_settings_file_keeps_auto_claim_on(settings_path):
    settings_path.write_text('{"games_to_watch": ["Game"]}', encoding="utf-8")
    assert Settings().auto_claim == {"enabled": True, "games": {}, "campaigns": {}}


@pytest.mark.parametrize("stored", ["off", {"enabled": "no"}, {"games": []}])
def test_invalid_stored_auto_claim_falls_back_to_the_default(settings_path, stored):
    settings_path.write_text(json.dumps({"auto_claim": stored}), encoding="utf-8")
    assert Settings().auto_claim == {"enabled": True, "games": {}, "campaigns": {}}


def test_saved_overrides_survive_a_reload(settings_path):
    stored = {"enabled": False, "games": {"1": True}, "campaigns": {"camp": False}}
    settings_path.write_text(json.dumps({"auto_claim": stored}), encoding="utf-8")
    settings = Settings()
    assert settings.auto_claim == stored
    settings.save()
    assert Settings().auto_claim == stored


@pytest.mark.asyncio
async def test_settings_manager_applies_clears_and_reports_policy_changes(settings_path):
    changed = MagicMock()
    manager = SettingsManager(AsyncMock(), Settings(), MagicMock(), on_change=MagicMock(),
                              on_auto_claim_change=changed, reload_debounce_seconds=0)
    manager.update_settings({"auto_claim": {"enabled": False, "campaigns": {"camp": True}}})
    assert manager.get_settings()["auto_claim"] == {"enabled": False, "games": {}, "campaigns": {"camp": True}}
    changed.assert_called_once_with()
    manager.update_settings({"auto_claim": {"campaigns": {"camp": None}}})
    assert Settings().auto_claim == {"enabled": False, "games": {}, "campaigns": {}}
    manager.update_settings({"auto_claim": {"enabled": False}})
    assert changed.call_count == 2
    await asyncio.sleep(0.01)
    manager._on_change.assert_called()


@pytest.mark.asyncio
async def test_manual_mode_never_sends_a_claim_and_automatic_mode_does():
    campaign = _campaign([_drop_data("a", minutes=30, claim_id="inst")])
    drop = campaign.timed_drops["a"]
    assert drop.claim_held and not drop.can_auto_claim
    assert await drop.claim() is False
    campaign._twitch.gql_request.assert_not_awaited()

    campaign._twitch.settings.auto_claim["campaigns"]["camp"] = True
    assert not drop.claim_held and drop.can_auto_claim
    assert await drop.claim() is True
    campaign._twitch.gql_request.assert_awaited_once()


@pytest.mark.asyncio
async def test_websocket_claim_event_holds_the_drop_and_frees_unrelated_drops():
    campaign = _campaign([
        _drop_data("a", minutes=29),
        _drop_data("b", pre=["a"]),
        _drop_data("c", pre=["b"]),
        _drop_data("free"),
    ])
    twitch = campaign._twitch
    twitch._drops = campaign.timed_drops
    twitch.watching_channel.get_with_default.return_value = None
    twitch.gui.inv = InventoryManager(AsyncMock(), MagicMock())
    await twitch.gui.inv.add_campaign(campaign)
    event = {"type": "drop-claim", "data": {"drop_id": "a", "drop_instance_id": "inst"}}

    await MessageHandlerService(twitch).process_drops(1, event)

    a, b, c, free = (campaign.timed_drops[i] for i in ("a", "b", "c", "free"))
    twitch.gql_request.assert_not_awaited()
    twitch.request_games_update.assert_called_once_with()
    assert a.claim_held and not a.is_claimed and a.current_minutes == 30
    assert not a.can_earn()
    assert b.waiting_for_claim and c.waiting_for_claim and not free.waiting_for_claim
    assert not b.can_earn() and not c.can_earn() and free.can_earn()
    assert campaign.can_earn()
    by_id = {entry["id"]: entry for entry in twitch.gui.inv.get_campaigns()[0]["drops"]}
    assert by_id["a"]["claim_held"] and by_id["b"]["waiting_for_claim"]
    assert twitch.gui.inv.get_campaigns()[0]["game_id"] == "1"


@pytest.mark.asyncio
async def test_finished_manual_prerequisite_does_not_pin_the_miner():
    campaign = _campaign([_drop_data("a", minutes=30, claim_id="inst"), _drop_data("b", pre=["a"])])
    assert campaign.finished is False
    assert not campaign.can_earn() and campaign.first_drop is None


async def _games_update_sweep(campaign):
    client = MagicMock()
    client.inventory = [campaign]
    client._message_handler_service = campaign._twitch._message_handler_service
    client.wanted_games = []
    client.settings = campaign._twitch.settings
    client.settings.games_to_watch = []
    client._health_task = object()
    client.get_auth = AsyncMock(return_value=MagicMock(user_id=1))
    client.websocket.start = AsyncMock()
    client._irc_service.start = AsyncMock()
    client._watch_service.watch_loop = AsyncMock()
    client.daily_watch.run = AsyncMock()
    client._scheduler_service.run_scheduler = AsyncMock()
    client._campaign_alert_service.check_and_alert = AsyncMock()
    client.settings.idle_use_followed = False
    client._stream_selector.get_wanted_games.return_value = []
    client.is_manual_mode.return_value = False
    client._state = State.GAMES_UPDATE

    class Stop(Exception):
        pass

    def change_state(state):
        if state is State.CHANNELS_CLEANUP:
            raise Stop

    client.change_state = change_state
    with pytest.raises(Stop):
        await Twitch._run(client)
    return client


@pytest.mark.asyncio
async def test_inventory_sweep_marks_missed_completion_as_held_without_claiming():
    campaign = _campaign([_drop_data("a", minutes=30)])
    client = await _games_update_sweep(campaign)
    drop = campaign.timed_drops["a"]
    assert drop.claim_id is not None and drop.claim_held
    campaign._twitch.gql_request.assert_not_awaited()
    client.gui.inv.update_drop.assert_called_once_with(drop)


@pytest.mark.asyncio
async def test_inventory_sweep_claims_in_automatic_mode():
    campaign = _campaign([_drop_data("a", minutes=30, claim_id="inst")],
                         auto_claim=AutoClaimPolicy.merge({"enabled": False, "campaigns": {"camp": True}}))
    await _games_update_sweep(campaign)
    assert campaign.timed_drops["a"].is_claimed
    campaign._twitch.gql_request.assert_awaited_once()


def test_settings_mock_without_policy_keeps_auto_claim():
    campaign = _campaign([_drop_data("a", minutes=30, claim_id="inst")])
    campaign._twitch.settings = SimpleNamespace()
    assert campaign.timed_drops["a"].can_auto_claim
