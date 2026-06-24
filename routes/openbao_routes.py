"""
openbao_routes.py

OpenBao (Vault-compatible) secrets backend — config and health endpoints.
Stores connection details in data/openbao.json (token is stored locally;
for production, prefer injecting OPENBAO_TOKEN via env var and omitting
the file-based token store).

These routes configure the OpenBaoProvider used by PluginManager to store
plugin settings (MCP URLs, auth headers) in a HashiCorp Vault / OpenBao KV
v2 store instead of plain JSON files on disk.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel

from core.middleware import require_admin
from core.platform_compat import safe_chmod
from src.constants import OPENBAO_FILE as _OPENBAO_FILE
from src.plugin_settings_provider import OpenBaoProvider

logger = logging.getLogger(__name__)

OPENBAO_FILE = Path(_OPENBAO_FILE)


# ── Config persistence ────────────────────────────────────────────────────────

def _load_config() -> dict:
    """Load OpenBao connection config from disk (token included)."""
    # Also honour env-var overrides so containers can inject config without a file.
    env_url = os.environ.get("OPENBAO_URL", "").strip()
    env_token = os.environ.get("OPENBAO_TOKEN", "").strip()
    if OPENBAO_FILE.exists():
        try:
            data = json.loads(OPENBAO_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if env_url:
                    data["url"] = env_url
                if env_token:
                    data["token"] = env_token
                return data
        except Exception:
            pass
    return {"url": env_url, "token": env_token, "mount": "secret", "prefix": "odysseus/plugins"}


def _save_config(cfg: dict) -> None:
    """Persist OpenBao config with owner-only permissions from the start.

    Uses os.open so the file is created at 0o600 atomically — no window where
    a world-readable file exists before chmod runs. Falls back to write_text
    + chmod on platforms where os.open flags differ (Windows).
    """
    OPENBAO_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(cfg, indent=2)
    try:
        fd = os.open(str(OPENBAO_FILE), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        # fchmod normalizes permissions on both new and existing files — O_CREAT
        # mode is ignored when the file already exists (inode is reused).
        try:
            os.fchmod(fd, 0o600)
        except (AttributeError, OSError):
            pass  # Windows: no-op
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
    except (AttributeError, OSError):
        # Fallback for platforms that don't honour the mode in os.open
        OPENBAO_FILE.write_text(payload, encoding="utf-8")
        safe_chmod(str(OPENBAO_FILE), 0o600)


# ── Provider singleton helpers ────────────────────────────────────────────────

def get_provider() -> OpenBaoProvider | None:
    """Build an OpenBaoProvider from the stored config, or None if unconfigured."""
    cfg = _load_config()
    return OpenBaoProvider.from_config(cfg)


# ── Routes ────────────────────────────────────────────────────────────────────

class OpenBaoConfigRequest(BaseModel):
    url: str = ""
    token: str = ""
    mount: str = "secret"
    prefix: str = "odysseus/plugins"


def setup_openbao_routes():
    router = APIRouter(prefix="/api/openbao", tags=["openbao"])

    @router.get("/config")
    async def get_config(request: Request):
        """Return current OpenBao config (token is redacted)."""
        require_admin(request)
        cfg = _load_config()
        return {
            "url": cfg.get("url", ""),
            "mount": cfg.get("mount", "secret"),
            "prefix": cfg.get("prefix", "odysseus/plugins"),
            "token_set": bool(cfg.get("token")),
            "configured": bool(cfg.get("url") and cfg.get("token")),
        }

    @router.post("/config")
    async def save_config(req: OpenBaoConfigRequest, request: Request):
        """Save OpenBao connection settings and verify connectivity."""
        require_admin(request)
        cfg = _load_config()
        cfg["url"] = req.url.strip().rstrip("/")
        cfg["mount"] = req.mount.strip().strip("/") or "secret"
        cfg["prefix"] = req.prefix.strip().strip("/") or "odysseus/plugins"
        if req.token.strip():
            cfg["token"] = req.token.strip()
        _save_config(cfg)

        # Probe connectivity immediately after saving
        provider = OpenBaoProvider.from_config(cfg)
        if provider is None:
            return {"ok": True, "probe": None, "message": "Saved (no token — probe skipped)"}
        probe = provider.probe()
        return {"ok": True, "probe": probe}

    @router.post("/test")
    async def test_connection(request: Request):
        """Test the current OpenBao connection without changing config."""
        require_admin(request)
        provider = get_provider()
        if provider is None:
            return {"ok": False, "error": "OpenBao not configured (url or token missing)"}
        probe = provider.probe()
        return {"ok": probe["ok"], "version": probe.get("version"), "error": probe.get("error")}

    @router.delete("/config")
    async def clear_config(request: Request):
        """Remove the stored OpenBao config (reverts to LocalJSONProvider)."""
        require_admin(request)
        if OPENBAO_FILE.exists():
            OPENBAO_FILE.unlink()
        return {"ok": True, "message": "OpenBao config cleared — reverted to local JSON storage"}

    return router
