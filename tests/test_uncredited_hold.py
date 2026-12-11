"""A regular drop Twitch does not credit is held across inventory reloads."""

import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from src.config.constants import MAX_EXTRA_MINUTES, UNCREDITED_RETRY
from src.models.campaign import DropsCampaign


def _campaign(minutes=10):
    now = datetime.now(timezone.utc)
    twitch = MagicMock()
    twitch.settings.blacklisted_drop_ids = []
    twitch.settings.drop_name_blacklist = []
    twitch.settings.ignored_campaign_ids = []
    twitch.settings.auto_add_excluded_games = []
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
        "timeBasedDrops": [{
            "id": "drop",
            "name": "Drop",
            "benefitEdges": [{"benefit": {
                "id": "b", "name": "B", "distributionType": "DIRECT_ENTITLEMENT",
                "imageAssetURL": "http://img",
            }}],
            "startAt": (now - timedelta(hours=1)).isoformat(),
            "endAt": (now + timedelta(days=1)).isoformat(),
            "requiredMinutesWatched": 60,
            "preconditionDrops": [],
            "self": {"currentMinutesWatched": minutes, "isClaimed": False, "dropInstanceID": None},
        }],
    }
    return DropsCampaign(twitch, data, {})


def _reload(previous, minutes=10, *, capped=True):
    """Rebuild like an inventory reload after the previous drop ran to the cutoff."""
    if capped:
        previous.extra_current_minutes = MAX_EXTRA_MINUTES
    drop = _campaign(minutes).timed_drops["drop"]
    drop.retain_uncredited_hold(previous)
    return drop


def _first():
    return _campaign().timed_drops["drop"]


def test_second_uncredited_cutoff_holds_the_drop_for_the_retry_period(caplog):
    with caplog.at_level(logging.INFO, logger="TwitchDrops"):
        first = _reload(_first())
        assert first.can_earn() and first._uncredited_until is None
        held = _reload(first)
        still = _reload(held, capped=False)
    assert not held.can_earn() and not still.can_earn()
    assert held.extra_current_minutes == 0 and held.current_minutes == 10
    assert still._uncredited_until == held._uncredited_until
    left = held._uncredited_until - datetime.now(timezone.utc)
    assert timedelta(hours=5, minutes=59) < left <= UNCREDITED_RETRY
    assert sum("did not credit" in r.getMessage() for r in caplog.records) == 1
    held._uncredited_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert held.can_earn()


@pytest.mark.parametrize("case", [
    "progress", "reset", "claimed", "other_campaign", "below_cap", "expired", "ends_soon",
])
def test_uncredited_hold_is_not_set_or_kept(case):
    first = _reload(_first())
    if case == "expired":
        first = _reload(first)
        first._uncredited_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        first.extra_current_minutes = 0
    if case == "below_cap":
        first.extra_current_minutes = MAX_EXTRA_MINUTES - 1
    reloaded = _campaign({"progress": 11, "reset": 0}.get(case, 10)).timed_drops["drop"]
    if case == "claimed":
        reloaded.is_claimed = True
    elif case == "other_campaign":
        reloaded.campaign.id = "other"
    elif case == "ends_soon":
        # 50 minutes left plus one cutoff of slack no longer fit before the end
        reloaded.ends_at = datetime.now(timezone.utc) + timedelta(minutes=60)
    if case not in ("below_cap", "expired"):
        first.extra_current_minutes = MAX_EXTRA_MINUTES
    reloaded.retain_uncredited_hold(first)
    assert reloaded._uncredited_until is None
    assert reloaded.can_earn() is (case != "claimed")


def test_a_first_cutoff_older_than_the_retry_period_does_not_count():
    first = _reload(_first())
    first._uncredited_since -= UNCREDITED_RETRY
    idle = _reload(first, capped=False)
    assert idle._uncredited_since is None
    second = _reload(idle)
    assert second.can_earn() and second._uncredited_since is not None
    assert not _reload(second).can_earn()


def test_a_first_cutoff_survives_a_reload_without_mining():
    first = _reload(_first())
    idle = _reload(first, capped=False)
    assert idle._uncredited_since == first._uncredited_since
    assert not _reload(idle).can_earn()


@pytest.mark.parametrize(("left", "wanted"), [(timedelta(minutes=30), True), (timedelta(hours=2), False)])
def test_a_hold_ends_like_a_later_start(left, wanted):
    held = _reload(_reload(_first()))
    held._uncredited_until = datetime.now(timezone.utc) + left
    next_hour = datetime.now(timezone.utc) + timedelta(hours=1)
    assert not held.can_earn() and not held.campaign.can_earn()
    assert held.campaign.can_earn_within(next_hour) is wanted
    assert held._uncredited_until in held.campaign.time_triggers
