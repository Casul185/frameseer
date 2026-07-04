"""Paths, user config (config.json), and binary discovery for Frameseer. Stdlib only.

User-tunable values live in ``config.json`` next to the package (see
``config.example.json``); anything missing falls back to a safe default, and a
corrupt file never prevents Frameseer from running.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config.json"

DEFAULTS: dict[str, Any] = {
    # A label for this machine, used in telemetry payloads.
    "node_name": "gaming-pc",
    # Where Frameseer keeps its database, caches, and raw captures.
    # Empty -> <project root>/frameseer_data.
    "data_dir": "",
    # Full path to PresentMon-x64.exe. Empty -> probe the known AMD bundle
    # locations (AMD Adrenalin ships PresentMon).
    "presentmon_path": "",
    # Optional outbound-only telemetry. DISABLED by default. When enabled,
    # `frameseer report <game>` POSTs a JSON summary to `endpoint`; `token`,
    # if set, is sent as an "Authorization: Bearer <token>" header.
    "telemetry": {
        "enabled": False,
        "endpoint": "",
        "token": "",
        "timeout_sec": 3.0,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(path: Path | None = None) -> dict[str, Any]:
    """Load config.json merged over DEFAULTS. Never raises on a bad file."""
    path = path or CONFIG_PATH
    if path.exists():
        try:
            user = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(user, dict):
                return _deep_merge(DEFAULTS, user)
        except Exception:
            pass
    return copy.deepcopy(DEFAULTS)


_CFG = load_config()

NODE_NAME: str = str(_CFG.get("node_name", ""))
TELEMETRY: dict = dict(_CFG.get("telemetry", {}) or {})

FRAMESEER_DIR = (Path(_CFG["data_dir"]) if _CFG.get("data_dir")
              else PROJECT_ROOT / "frameseer_data")
DB_PATH = FRAMESEER_DIR / "frameseer.db"
CACHE_DIR = FRAMESEER_DIR / "cache"                            # PCGW per-game cache
CAPTURE_DIR = FRAMESEER_DIR / "captures"                       # raw PresentMon CSVs

USER_AGENT = "FrameseerAdvisor/0.1 (game performance advisor)"
PCGW_API = "https://www.pcgamingwiki.com/w/api.php"
PCGW_APPID = "https://www.pcgamingwiki.com/api/appid.php"

# Default PresentMon locations to probe (AMD bundles presentmon-x64.exe).
PRESENTMON_CANDIDATES = [
    r"C:\Program Files\AMD\CNext\CNext\PresentMon-x64.exe",
]


def ensure_dirs() -> None:
    for d in (FRAMESEER_DIR, CACHE_DIR, CAPTURE_DIR):
        d.mkdir(parents=True, exist_ok=True)


def find_presentmon() -> str | None:
    """Locate PresentMon-x64.exe (config override, then the AMD bundle).

    Returns None if not found."""
    configured = str(_CFG.get("presentmon_path", "") or "")
    if configured and os.path.isfile(configured):
        return configured
    for c in PRESENTMON_CANDIDATES:
        if os.path.isfile(c):
            return c
    amd = Path(r"C:\Program Files\AMD")
    if amd.is_dir():
        for p in amd.rglob("PresentMon*.exe"):
            return str(p)
    return None
