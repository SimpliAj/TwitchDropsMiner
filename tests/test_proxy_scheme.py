from src.web.app import _proxy_problem


def test_socks4_and_bad_schemes_are_explained():
    assert "socks5://" in _proxy_problem("socks4://1.2.3.4:1080")
    assert "socks5://" in _proxy_problem("socks5://1.2.3.4")  # no port
    assert "http://" in _proxy_problem("1.2.3.4:8080")


def test_http_socks5_and_empty_are_fine():
    assert _proxy_problem("http://user:pw@1.2.3.4:8080") is None
    assert _proxy_problem("https://proxy.example:443") is None
    assert _proxy_problem("socks5://1.2.3.4:1080") is None
    assert _proxy_problem("socks5h://proxy.example:1080") is None
    assert _proxy_problem("") is None and _proxy_problem(None) is None
