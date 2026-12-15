import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# sys.modules[name] = None makes `import name` raise ImportError, like a missing package.
SCRIPT = """
import sys
sys.modules['aiohttp_socks'] = None
import src.utils as u
from src.web.app import _proxy_problem
assert u.request_proxy('http://1.2.3.4:8080') == 'http://1.2.3.4:8080'
assert u.proxy_connector('http://1.2.3.4:8080') is None
assert 'aiohttp-socks' in _proxy_problem('socks5://1.2.3.4:1080')
try:
    u.proxy_connector('socks5://1.2.3.4:1080')
except RuntimeError:
    pass
else:
    raise AssertionError('SOCKS without aiohttp-socks must not fall back to a direct connection')
"""


def test_starts_without_aiohttp_socks_and_refuses_socks():
    result = subprocess.run([sys.executable, "-c", SCRIPT], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
