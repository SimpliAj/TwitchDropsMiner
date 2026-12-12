import asyncio
from types import SimpleNamespace

from src.core.client import Twitch
from src.services.channel_service import ChannelService


class _Stub(SimpleNamespace):
    __hash__ = object.__hash__


def _ch(login, viewers, game="g", drops=True):
    stream = SimpleNamespace(drops_enabled=False)
    return _Stub(
        name=login, _login=login, viewers=viewers, game=game, _stream=stream,
        drops_enabled=drops, _has_earnable_drops=lambda: drops,
    )


CHANNELS = [_ch("big", 5000), _ch("fsmall", 3), _ch("fbig", 900), _ch("mid", 200)]


def test_followed_first_then_viewers():
    out = ChannelService.order_by_viewers(CHANNELS, False, {"fsmall", "fbig"})
    assert [c.name for c in out] == ["fbig", "fsmall", "big", "mid"]


def test_followed_tiebreak_prefer_small():
    out = ChannelService.order_by_viewers(CHANNELS, True, {"fsmall", "fbig"})
    assert [c.name for c in out] == ["fsmall", "fbig", "mid", "big"]


def test_no_followed_unchanged():
    assert ChannelService.order_by_viewers(CHANNELS) == ChannelService.order_by_viewers(CHANNELS, False, set())


def _client(logins, channels, wanted=("g",), idle=()):
    t = object.__new__(Twitch)
    t.settings = SimpleNamespace(idle_channels=list(idle))
    t.wanted_games = list(wanted)
    t.calls = 0

    async def live():
        t.calls += 1
        return logins

    t.batches = []

    async def gql(ops):
        t.batches.append(len(ops))
        return [None] * len(ops)

    async def from_info(login, response):
        return channels.get(login)

    t._fetch_followed_live_logins = live
    t.gql_request = gql
    t._channel_from_stream_info = from_info
    return t


def test_discover_adds_eligible_followed_and_skips_known():
    ok, wrong_game, no_drops = _ch("ok", 5), _ch("wg", 5, game="x"), _ch("nd", 5, drops=False)
    t = _client(["ok", "wg", "nd", "off", "known"], {"ok": ok, "wg": wrong_game, "nd": no_drops})
    pool = {_ch("known", 1)}
    followed = asyncio.run(t._discover_followed_channels(pool))
    assert followed == {"ok", "wg", "nd", "off", "known"}
    assert ok in pool and wrong_game not in pool and no_drops not in pool


def test_discover_none_followed_is_noop():
    t = _client([], {})
    pool = set()
    assert asyncio.run(t._discover_followed_channels(pool)) == set()
    assert pool == set()


def test_discover_batches_lookups_by_20():
    t = _client([f"u{i:02}" for i in range(45)], {})
    asyncio.run(t._discover_followed_channels(set()))
    assert t.batches == [20, 20, 5]


def test_idle_channels_first_in_list_order():
    out = ChannelService.order_by_viewers(
        CHANNELS, False, {"fsmall", "fbig", "mid"}, ["mid", "fsmall"],
    )
    assert [c.name for c in out] == ["mid", "fsmall", "fbig", "big"]


def test_idle_without_followed_still_first_and_no_idle_unchanged():
    assert [c.name for c in ChannelService.order_by_viewers(CHANNELS, False, (), ["mid"])] == ["mid", "big", "fbig", "fsmall"]
    assert ChannelService.order_by_viewers(CHANNELS, True, {"fbig"}) == ChannelService.order_by_viewers(CHANNELS, True, {"fbig"}, ())


def test_discover_looks_up_idle_channels_with_same_checks():
    idle, wrong = _ch("idlech", 5), _ch("idlewg", 5, game="x")
    t = _client([], {"idlech": idle, "idlewg": wrong}, idle=["IdleCh", "idlewg"])
    pool = set()
    followed = asyncio.run(t._discover_followed_channels(pool))
    assert followed == {"idlech", "idlewg"}
    assert pool == {idle}
