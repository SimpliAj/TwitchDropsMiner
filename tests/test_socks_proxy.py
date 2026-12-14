"""SOCKS5 proxies route through an aiohttp-socks connector (port of upstream 40155b29)."""

import ssl
from types import SimpleNamespace
from unittest.mock import MagicMock

import aiohttp
import pytest
from aiohttp_socks import ProxyConnectionError, ProxyTimeoutError

from src.api.http_client import HTTPClient
from src.utils import proxy_connector, request_proxy, socks_proxy
from src.utils.proxy import SocksConnector


@pytest.mark.parametrize(("proxy", "socks"), [
    ("socks5://1.2.3.4:1080", True),
    ("socks5h://proxy.example:1080", True),
    ("socks5://user:pw@1.2.3.4:1080", True),
    ("socks5://1.2.3.4", False),
    ("socks4://1.2.3.4:1080", False),
    ("http://1.2.3.4:8080", False),
    ("", False),
    (None, False),
])
def test_only_a_usable_socks5_setting_moves_into_the_connector(proxy, socks):
    assert socks_proxy(proxy) == (proxy if socks else None)
    assert request_proxy(proxy) == (None if socks or not proxy else proxy)


@pytest.mark.asyncio
async def test_connector_resolves_at_the_proxy():
    connector = proxy_connector("socks5://proxy.example:1080", limit=5)
    assert isinstance(connector, SocksConnector) and connector.limit == 5
    assert proxy_connector("http://1.2.3.4:8080") is None
    await connector.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("error", "expected"), [
    (ProxyTimeoutError("slow"), aiohttp.ConnectionTimeoutError),
    (ProxyConnectionError(111, "refused"), aiohttp.ClientConnectorError),
    (ssl.SSLError("bad"), aiohttp.ClientConnectorSSLError),
    (ConnectionResetError("reset"), aiohttp.ClientConnectorError),
])
async def test_socks_errors_become_aiohttp_connection_errors(monkeypatch, error, expected):
    async def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr("aiohttp_socks.ProxyConnector._wrap_create_connection", fail)
    connector = proxy_connector("socks5://1.2.3.4:1080")
    req = MagicMock(host="www.twitch.tv")
    req.connection_key = MagicMock()
    with pytest.raises(expected):
        await connector._wrap_create_connection(req=req)
    await connector.close()


@pytest.mark.asyncio
async def test_changed_socks_setting_rebuilds_the_session_and_keeps_cookies():
    settings = SimpleNamespace(proxy="", connection_quality=1)
    client = HTTPClient(settings, MagicMock(), MagicMock(), MagicMock(USER_AGENT="ua"))
    first = await client.get_session()
    assert await client.get_session() is first
    settings.proxy = "socks5://1.2.3.4:1080"
    second = await client.get_session()
    assert second is not first and second.cookie_jar is first.cookie_jar
    assert isinstance(second.connector, SocksConnector) and not first.closed
    settings.proxy = "http://1.2.3.4:8080"  # per-request proxy again
    third = await client.get_session()
    assert type(third.connector) is aiohttp.TCPConnector
    await third.close()
    for session in client._retired_sessions:
        await session.close()
