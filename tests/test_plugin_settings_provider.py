"""Tests for LocalJSONProvider, OpenBaoProvider, and SettingsProvider protocol."""
import json
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest
from src.plugin_settings_provider import LocalJSONProvider, OpenBaoProvider, SettingsProvider


def test_load_returns_empty_when_file_missing(tmp_path):
    provider = LocalJSONProvider(tmp_path / "settings")
    assert provider.load("my-plugin") == {}


def test_save_creates_file_and_load_reads_it(tmp_path):
    provider = LocalJSONProvider(tmp_path / "settings")
    data = {"enabled": True, "services": {}, "settings": {"key": "val"}}
    provider.save("my-plugin", data)
    assert provider.load("my-plugin") == data


def test_save_creates_directory_if_missing(tmp_path):
    settings_dir = tmp_path / "deep" / "nested" / "settings"
    provider = LocalJSONProvider(settings_dir)
    provider.save("my-plugin", {"enabled": False})
    assert settings_dir.is_dir()


def test_save_writes_pretty_json(tmp_path):
    provider = LocalJSONProvider(tmp_path)
    provider.save("p", {"enabled": True})
    raw = (tmp_path / "p.json").read_text()
    assert "\n" in raw  # pretty-printed


def test_load_returns_empty_on_corrupt_json(tmp_path):
    settings_dir = tmp_path / "settings"
    settings_dir.mkdir()
    (settings_dir / "my-plugin.json").write_text("not json !!")
    provider = LocalJSONProvider(settings_dir)
    assert provider.load("my-plugin") == {}


def test_save_overwrites_existing_file(tmp_path):
    provider = LocalJSONProvider(tmp_path)
    provider.save("p", {"enabled": False})
    provider.save("p", {"enabled": True})
    assert provider.load("p")["enabled"] is True


def test_separate_plugins_do_not_collide(tmp_path):
    provider = LocalJSONProvider(tmp_path)
    provider.save("alpha", {"x": 1})
    provider.save("beta", {"x": 2})
    assert provider.load("alpha")["x"] == 1
    assert provider.load("beta")["x"] == 2


def test_local_json_provider_implements_protocol(tmp_path):
    provider = LocalJSONProvider(tmp_path)
    assert isinstance(provider, SettingsProvider)


# ── OpenBaoProvider ───────────────────────────────────────────────────────────

def _mock_resp(status_code: int, body: dict | None = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = body or {}
    resp.raise_for_status = MagicMock()
    if status_code >= 400:
        resp.raise_for_status.side_effect = Exception(f"HTTP {status_code}")
    return resp


def _provider(**kwargs) -> OpenBaoProvider:
    return OpenBaoProvider(
        url=kwargs.get("url", "http://bao.local:8200"),
        token=kwargs.get("token", "test-token"),
        mount=kwargs.get("mount", "secret"),
        prefix=kwargs.get("prefix", "odysseus/plugins"),
    )


def test_openbao_load_returns_settings_on_200():
    p = _provider()
    body = {"data": {"data": {"enabled": True, "services": {}}}}
    with patch.object(p._httpx, "get", return_value=_mock_resp(200, body)):
        result = p.load("my-plugin")
    assert result == {"enabled": True, "services": {}}


def test_openbao_load_returns_empty_on_404():
    p = _provider()
    with patch.object(p._httpx, "get", return_value=_mock_resp(404)):
        result = p.load("my-plugin")
    assert result == {}


def test_openbao_load_returns_empty_on_exception():
    p = _provider()
    with patch.object(p._httpx, "get", side_effect=Exception("connection refused")):
        result = p.load("my-plugin")
    assert result == {}


def test_openbao_save_posts_correct_url():
    p = _provider()
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["body"] = json.loads(kwargs["content"])
        return _mock_resp(200)

    with patch.object(p._httpx, "post", side_effect=fake_post):
        p.save("my-plugin", {"enabled": True})

    assert "my-plugin" in captured["url"]
    assert captured["body"] == {"data": {"enabled": True}}


def test_openbao_save_raises_on_http_error():
    p = _provider()
    with patch.object(p._httpx, "post", return_value=_mock_resp(403)):
        with pytest.raises(Exception):
            p.save("my-plugin", {})


def test_openbao_secret_url_uses_mount_and_prefix():
    p = _provider(mount="kv", prefix="apps/odysseus")
    url = p._secret_url("beat")
    assert url == "http://bao.local:8200/v1/kv/data/apps/odysseus/beat"


def test_openbao_probe_ok_on_200():
    p = _provider()
    body = {"version": "2.0.0"}
    with patch.object(p._httpx, "get", return_value=_mock_resp(200, body)):
        result = p.probe()
    assert result["ok"] is True
    assert result["version"] == "2.0.0"


def test_openbao_probe_ok_on_standby_429():
    p = _provider()
    with patch.object(p._httpx, "get", return_value=_mock_resp(429, {})):
        result = p.probe()
    assert result["ok"] is True


def test_openbao_probe_fails_on_connection_error():
    p = _provider()
    with patch.object(p._httpx, "get", side_effect=Exception("refused")):
        result = p.probe()
    assert result["ok"] is False
    assert "refused" in result["error"]


def test_openbao_from_config_returns_none_when_missing_url():
    assert OpenBaoProvider.from_config({"token": "tok"}) is None


def test_openbao_from_config_returns_none_when_missing_token():
    assert OpenBaoProvider.from_config({"url": "http://x"}) is None


def test_openbao_from_config_returns_provider_when_complete():
    p = OpenBaoProvider.from_config({"url": "http://x:8200", "token": "tok"})
    assert isinstance(p, OpenBaoProvider)


def test_openbao_implements_protocol():
    p = _provider()
    assert isinstance(p, SettingsProvider)
