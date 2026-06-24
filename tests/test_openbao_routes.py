"""Tests for /api/openbao/* endpoints."""
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routes.openbao_routes import setup_openbao_routes, _save_config, _load_config, OPENBAO_FILE


def _make_app() -> TestClient:
    app = FastAPI()
    # Bypass admin auth middleware — not present in test app
    app.include_router(setup_openbao_routes())
    return TestClient(app, raise_server_exceptions=True)


def _patch_admin(monkeypatch):
    """Stub out require_admin so test client doesn't need auth headers."""
    monkeypatch.setattr("routes.openbao_routes.require_admin", lambda req: None)


@pytest.fixture(autouse=True)
def isolate_openbao_file(tmp_path, monkeypatch):
    """Redirect OPENBAO_FILE to a temp location for each test."""
    fake_path = tmp_path / "openbao.json"
    monkeypatch.setattr("routes.openbao_routes.OPENBAO_FILE", fake_path)
    yield fake_path


# ── GET /api/openbao/config ───────────────────────────────────────────────────

def test_get_config_unconfigured(monkeypatch, isolate_openbao_file):
    _patch_admin(monkeypatch)
    client = _make_app()
    resp = client.get("/api/openbao/config")
    assert resp.status_code == 200
    data = resp.json()
    assert data["configured"] is False
    assert data["token_set"] is False


def test_get_config_does_not_return_token(monkeypatch, isolate_openbao_file, tmp_path):
    _patch_admin(monkeypatch)
    isolate_openbao_file.write_text(json.dumps({
        "url": "http://bao:8200",
        "token": "super-secret",
        "mount": "secret",
        "prefix": "odysseus/plugins",
    }))
    client = _make_app()
    resp = client.get("/api/openbao/config")
    assert resp.status_code == 200
    data = resp.json()
    assert "token" not in data
    assert data["token_set"] is True
    assert data["configured"] is True
    assert data["url"] == "http://bao:8200"


# ── POST /api/openbao/config ──────────────────────────────────────────────────

def test_post_config_saves_and_probes(monkeypatch, isolate_openbao_file):
    _patch_admin(monkeypatch)
    fake_probe = {"ok": True, "version": "2.0.0", "error": None}

    with patch("routes.openbao_routes.OpenBaoProvider") as MockProvider:
        instance = MagicMock()
        instance.probe.return_value = fake_probe
        MockProvider.from_config.return_value = instance

        client = _make_app()
        resp = client.post("/api/openbao/config", json={
            "url": "http://bao:8200",
            "token": "mytoken",
            "mount": "secret",
            "prefix": "odysseus/plugins",
        })

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["probe"]["ok"] is True
    assert isolate_openbao_file.exists()
    saved = json.loads(isolate_openbao_file.read_text())
    assert saved["url"] == "http://bao:8200"
    assert saved["token"] == "mytoken"


def test_post_config_skips_probe_when_no_token(monkeypatch, isolate_openbao_file):
    _patch_admin(monkeypatch)
    with patch("routes.openbao_routes.OpenBaoProvider") as MockProvider:
        MockProvider.from_config.return_value = None
        client = _make_app()
        resp = client.post("/api/openbao/config", json={
            "url": "http://bao:8200",
            "token": "",
        })
    assert resp.status_code == 200
    assert resp.json()["probe"] is None


# ── POST /api/openbao/test ────────────────────────────────────────────────────

def test_test_connection_ok(monkeypatch, isolate_openbao_file):
    _patch_admin(monkeypatch)
    isolate_openbao_file.write_text(json.dumps({
        "url": "http://bao:8200", "token": "tok",
        "mount": "secret", "prefix": "odysseus/plugins",
    }))
    fake_probe = {"ok": True, "version": "2.0.1", "error": None}

    with patch("routes.openbao_routes.OpenBaoProvider") as MockProvider:
        instance = MagicMock()
        instance.probe.return_value = fake_probe
        MockProvider.from_config.return_value = instance

        client = _make_app()
        resp = client.post("/api/openbao/test")

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["version"] == "2.0.1"


def test_test_connection_unconfigured(monkeypatch, isolate_openbao_file):
    _patch_admin(monkeypatch)
    with patch("routes.openbao_routes.OpenBaoProvider") as MockProvider:
        MockProvider.from_config.return_value = None
        client = _make_app()
        resp = client.post("/api/openbao/test")
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "not configured" in resp.json()["error"]


# ── DELETE /api/openbao/config ────────────────────────────────────────────────

def test_delete_config_removes_file(monkeypatch, isolate_openbao_file):
    _patch_admin(monkeypatch)
    isolate_openbao_file.write_text(json.dumps({"url": "x", "token": "y"}))
    assert isolate_openbao_file.exists()
    client = _make_app()
    resp = client.delete("/api/openbao/config")
    assert resp.status_code == 200
    assert not isolate_openbao_file.exists()


def test_delete_config_when_not_exists_is_ok(monkeypatch, isolate_openbao_file):
    _patch_admin(monkeypatch)
    assert not isolate_openbao_file.exists()
    client = _make_app()
    resp = client.delete("/api/openbao/config")
    assert resp.status_code == 200
