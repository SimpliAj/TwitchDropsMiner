import json

import pytest

from src.web import app as web_app


@pytest.fixture
def configs(tmp_path, monkeypatch):
    local = tmp_path / "child" / "web_config.json"
    shared = tmp_path / "parent" / "web_auth.json"
    local.parent.mkdir()
    monkeypatch.setattr(web_app, "_DATA_DIR", local.parent)
    monkeypatch.setattr(web_app, "_WEB_CONFIG_FILE", local)
    monkeypatch.delenv("WEB_PASSWORD", raising=False)
    return local, shared


def test_instances_share_dashboard_auth_but_not_account_settings(configs, monkeypatch):
    local, shared = configs
    monkeypatch.setattr(web_app, "_WEB_AUTH_FILE", shared)
    web_app._save_web_config({"setup_done": True, "password": "first", "active_account": "local-only"})
    assert web_app._get_password() == "first"
    web_app._save_web_config({"setup_done": True, "password": "updated", "active_account": "local-only"})

    assert json.loads(shared.read_text()) == {"setup_done": True, "password": "updated"}
    assert json.loads(local.read_text())["active_account"] == "local-only"

    local.write_text(json.dumps({"active_account": "other"}))  # a second instance that never ran setup
    assert web_app._is_setup_done()
    assert web_app._get_password() == "updated"


def test_unset_auth_file_keeps_local_only_behaviour(configs, monkeypatch):
    local, shared = configs
    monkeypatch.setattr(web_app, "_WEB_AUTH_FILE", None)
    web_app._save_web_config({"setup_done": True, "password": "pw"})
    assert web_app._get_password() == "pw"
    assert not shared.exists()


def test_corrupt_shared_auth_file_does_not_fall_open(configs, monkeypatch):
    _, shared = configs
    shared.parent.mkdir()
    shared.write_text("{not json")
    monkeypatch.setattr(web_app, "_WEB_AUTH_FILE", shared)
    with pytest.raises(json.JSONDecodeError):
        web_app._is_setup_done()


def test_empty_shared_file_never_weakens_a_local_password(configs, monkeypatch):
    local, shared = configs
    local.write_text(json.dumps({"setup_done": True, "password": "local-pw"}))
    shared.parent.mkdir()
    shared.write_text(json.dumps({"setup_done": True, "password": ""}))
    monkeypatch.setattr(web_app, "_WEB_AUTH_FILE", shared)

    assert web_app._is_setup_done()  # first-run setup refused
    assert web_app._get_password() == "local-pw"  # login still required
    assert json.loads(shared.read_text())["password"] == "local-pw"  # seeded


def test_setup_is_refused_when_only_local_has_a_password(configs, monkeypatch):
    from fastapi.testclient import TestClient

    local, shared = configs
    local.write_text(json.dumps({"setup_done": True, "password": "local-pw"}))
    shared.parent.mkdir()
    shared.write_text("{}")
    monkeypatch.setattr(web_app, "_WEB_AUTH_FILE", shared)

    client = TestClient(web_app.app, base_url="http://127.0.0.1")
    resp = client.post("/__setup_post", data={"action": "skip"}, follow_redirects=False)
    assert resp.status_code in (302, 303)
    assert web_app._get_password() == "local-pw"


def test_shared_auth_file_is_owner_only(configs, monkeypatch):
    _, shared = configs
    monkeypatch.setattr(web_app, "_WEB_AUTH_FILE", shared)
    web_app._save_web_config({"setup_done": True, "password": "pw"})
    assert shared.stat().st_mode & 0o777 == 0o600
    assert shared.parent.stat().st_mode & 0o777 == 0o700
