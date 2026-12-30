"""A regular drop Twitch does not credit marks channels, then holds, and survives reloads."""

import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, PropertyMock, patch

from src.config.constants import MAX_EXTRA_MINUTES, UNCREDITED_CHANNELS, UNCREDITED_RETRY
from src.models.campaign import DropsCampaign


def _campaign(minutes=10, ids=("drop",)):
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
            "id": drop_id,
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
        } for drop_id in ids],
    }
    return DropsCampaign(twitch, data, {})


class _Chan:
    def __init__(self, cid):
        self.id = cid
        self.name = f"chan{cid}"
        self.game = None


def _fail(drop, channel):
    """Watch the channel until the extra-minute cutoff."""
    channel.game = drop.campaign.game
    drop.extra_current_minutes = MAX_EXTRA_MINUTES - 1
    drop.campaign.bump_minutes(channel)


def _drop():
    drop = _campaign().timed_drops["drop"]
    return drop


def test_failed_channel_is_marked_and_drop_stays_earnable(caplog):
    drop = _drop()
    a, b = _Chan(1), _Chan(2)
    a.game = b.game = drop.campaign.game
    with caplog.at_level(logging.INFO, logger="TwitchDrops"):
        _fail(drop, a)
    assert drop.extra_current_minutes == 0 and drop.can_earn()
    assert not drop.can_earn(a) and not drop.campaign.can_earn(a)
    assert drop.can_earn(b) and drop.campaign.can_earn(b)
    assert drop._failed_channels[1] in drop.campaign.time_triggers
    assert any("trying another channel (1/3)" in r.getMessage() for r in caplog.records)
    drop._failed_channels[1] = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert drop.can_earn(a)


def test_drops_sharing_a_channel_reach_the_cutoff_together():
    campaign = _campaign(ids=("drop", "drop2"))
    a, b = _Chan(1), _Chan(2)
    a.game = b.game = campaign.game
    for _ in range(MAX_EXTRA_MINUTES):
        campaign.bump_minutes(a)
    campaign.bump_minutes(b)
    for drop in campaign.drops:
        assert set(drop._failed_channels) == {1}  # b had only one minute
        assert drop.extra_current_minutes == 1


def test_third_channel_holds_one_hour_then_doubles_capped(caplog):
    drop = _drop()
    waits = []
    for _ in range(5):
        for cid in range(UNCREDITED_CHANNELS):
            assert drop._uncredited_until is None or cid == 0
            with caplog.at_level(logging.INFO, logger="TwitchDrops"):
                _fail(drop, _Chan(cid))
        assert not drop.can_earn() and drop._failed_channels == {}
        waits.append(drop._uncredited_until - datetime.now(timezone.utc))
        drop._uncredited_until = None  # hold over
    for wait, hours in zip(waits, (1, 2, 4, 6, 6)):
        assert timedelta(hours=hours, minutes=-1) < wait <= timedelta(hours=hours)
    assert waits[-1] <= UNCREDITED_RETRY
    assert any("did not credit" in r.getMessage() and "3 channels" in r.getMessage() for r in caplog.records)


def test_hold_is_a_time_trigger_and_ends_like_a_later_start():
    drop = _drop()
    for cid in range(3):
        _fail(drop, _Chan(cid))
    assert drop._uncredited_until in drop.campaign.time_triggers
    assert not drop.campaign.can_earn_within(datetime.now(timezone.utc) + timedelta(minutes=30))
    assert drop.campaign.can_earn_within(datetime.now(timezone.utc) + timedelta(hours=2))


def test_hold_respects_end_of_campaign_window():
    drop = _drop()
    # 50 minutes left plus one cutoff of slack no longer fit before the end
    drop.ends_at = datetime.now(timezone.utc) + timedelta(minutes=60)
    for cid in range(3):
        _fail(drop, _Chan(cid))
    assert drop._uncredited_until is None and drop._uncredited_strikes == 0 and drop.can_earn()
    # a window ending in 1.5 h cuts the 1 h hold short
    drop.ends_at = datetime.now(timezone.utc) + timedelta(minutes=50 + MAX_EXTRA_MINUTES + 20)
    for cid in range(3):
        _fail(drop, _Chan(cid))
    left = drop._uncredited_until - datetime.now(timezone.utc)
    assert timedelta(minutes=18) < left <= timedelta(minutes=20)


def test_credit_resets_everything():
    for credit in ("update", "claim_reload", "reload"):
        drop = _drop()
        for cid in range(3):
            _fail(drop, _Chan(cid))
        drop._failed_channels[9] = datetime.now(timezone.utc) + timedelta(hours=1)
        assert drop._uncredited_until and drop._uncredited_strikes == 1
        if credit == "update":
            drop.update_minutes(12)  # works on a held drop too
        else:
            fresh = _campaign().timed_drops["drop"]
            fresh.real_current_minutes = drop.real_current_minutes + (credit == "reload")
            if credit == "claim_reload":
                fresh.is_claimed = True
            fresh.retain_uncredited_state(drop)
            drop = fresh
        assert drop._uncredited_until is None and drop._uncredited_strikes == 0
        assert drop._failed_channels == {}


def test_claim_resets():
    drop = _drop()
    for cid in range(3):
        _fail(drop, _Chan(cid))
    drop._uncredited_strikes = 2
    drop._reset_uncredited()
    assert drop._uncredited_strikes == 0 and drop.can_earn()


def test_state_survives_a_reload_without_credit():
    drop = _drop()
    a = _Chan(1)
    a.game = drop.campaign.game
    _fail(drop, a)
    fresh = _campaign().timed_drops["drop"]
    fresh.retain_uncredited_state(drop)
    assert not fresh.can_earn(a) and fresh._failed_channels == drop._failed_channels
    for cid in (2, 3):
        _fail(fresh, _Chan(cid))
    reloaded = _campaign().timed_drops["drop"]
    reloaded.retain_uncredited_state(fresh)
    assert reloaded._uncredited_until == fresh._uncredited_until and not reloaded.can_earn()
    assert reloaded._uncredited_strikes == 1
    assert reloaded.uncredited_until == fresh._uncredited_until
    other = _campaign().timed_drops["drop"]
    other.campaign.id = "other"
    other.retain_uncredited_state(fresh)
    assert other._uncredited_until is None


def test_kept_hold_is_bounded_again_and_dropped_after_a_claim():
    drop = _drop()
    for cid in range(3):
        _fail(drop, _Chan(cid))
    assert drop._uncredited_until is not None
    # the campaign end moved in: the kept hold must leave room for a last attempt
    fresh = _campaign().timed_drops["drop"]
    fresh.campaign.ends_at = datetime.now(timezone.utc) + timedelta(minutes=50 + MAX_EXTRA_MINUTES + 10)
    fresh.retain_uncredited_state(drop)
    assert fresh._uncredited_until == fresh._last_start() < drop._uncredited_until
    # the last start already passed: the hold is released, never extended
    late = _campaign().timed_drops["drop"]
    late.campaign.ends_at = datetime.now(timezone.utc) + timedelta(minutes=30)
    late.retain_uncredited_state(drop)
    assert late._uncredited_until is None
    # a claim confirmed before the reload discards the hold
    drop.is_claimed = True
    claimed = _campaign().timed_drops["drop"]
    claimed.retain_uncredited_state(drop)
    assert claimed._uncredited_until is None and claimed._failed_channels == {}


def test_claim_on_its_way_keeps_a_drop_chain_earnable():
    campaign = _campaign(minutes=60, ids=("a", "b"))
    a, b = campaign.timed_drops["a"], campaign.timed_drops["b"]
    b.precondition_drops = ["a"]
    b.real_current_minutes = 0
    next_hour = datetime.now(timezone.utc) + timedelta(hours=1)
    assert not campaign.can_earn_within(next_hour)  # the gap: A done, B still locked
    assert campaign.claim_opens_next_drop
    with patch.object(type(a), "auto_claim_enabled", new_callable=PropertyMock, return_value=False):
        assert not campaign.claim_opens_next_drop  # a held claim won't open B by itself
    a.is_claimed = True
    assert not campaign.claim_opens_next_drop and campaign.can_earn_within(next_hour)


def test_reward_holds_survive_a_restart(tmp_path):
    from datetime import datetime, timedelta, timezone

    from src.models.reward_campaign import RewardLedger

    path = tmp_path / "reward_holds.json"
    now = datetime.now(timezone.utc)
    ledger = RewardLedger()
    ledger.load_holds(path, "u1")
    ledger.uncredited["held"] = (("IN_PROGRESS", 0, 0, None), now + timedelta(hours=6), True)
    ledger.uncredited["over"] = (("IN_PROGRESS", 0, 0, None), now - timedelta(minutes=1), True)
    ledger.uncredited_strikes["held"] = 2
    ledger.save_holds()

    restarted = RewardLedger()
    restarted.load_holds(path, "u1")
    assert set(restarted.uncredited) == {"held"}
    assert restarted.uncredited["held"][0] == ("IN_PROGRESS", 0, 0, None)
    assert restarted.uncredited["held"][2] is True
    assert restarted.uncredited_strikes == {"held": 2}

    other = RewardLedger()
    other.load_holds(path, "u2")  # another account must not inherit the holds
    assert other.uncredited == {} and other.uncredited_strikes == {}
