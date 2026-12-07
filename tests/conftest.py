import pytest

from src.services import game_complete, restart_reason


@pytest.fixture(autouse=True)
def _isolated_restart_file(tmp_path, monkeypatch):
    monkeypatch.setattr(restart_reason, "LAST_RESTART_FILE", tmp_path / "last_restart.json")


@pytest.fixture(autouse=True)
def _no_game_complete_in_claim_tests(monkeypatch):
    """finalize_drop_claim also runs this check; tests with fake campaigns don't model it."""
    monkeypatch.setattr(game_complete.game_complete, "check", lambda *args: False)
