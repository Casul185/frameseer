"""Passive startup update check — best-effort, fail-silent, cached 24h.

On an interactive run Frameseer makes at most one 2-second GET to the public
GitHub releases endpoint and, if a newer release exists, prints ONE line to
stderr. It never auto-updates and never nags. Everything is wrapped so any
failure (offline, timeout, rate-limit, JSON change, missing key) is silent and
the real command continues. Pure stdlib (urllib + json).
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

_NAME = "frameseer"
_REPO = "casul185/frameseer"
_ENV_OPTOUT = "FRAMESEER_NO_UPDATE_CHECK"
_LATEST_API = "https://api.github.com/repos/%s/releases/latest"
_RELEASES_PAGE = "https://github.com/%s/releases/latest"
_UA_CHECK = "frameseer-update-check"
_CACHE_TTL = 24 * 60 * 60
_CHECK_TIMEOUT = 2.0


def _optout() -> bool:
    val = os.environ.get(_ENV_OPTOUT, "")
    return bool(val) and val.strip().lower() not in ("0", "false")


def _cache_file() -> str:
    base = (os.environ.get("LOCALAPPDATA")
            or os.environ.get("XDG_CACHE_HOME")
            or os.path.expanduser("~/.cache"))
    d = os.path.join(base, _NAME)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "update_check.json")


def _read_cache() -> dict:
    try:
        with open(_cache_file(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_cache(now: float, latest: str | None) -> None:
    try:
        with open(_cache_file(), "w", encoding="utf-8") as fh:
            json.dump({"last_check_epoch": now, "latest_version": latest}, fh)
    except Exception:
        pass


def _strip_v(s) -> str:
    s = str(s or "").strip()
    return s[1:] if s[:1] in ("v", "V") else s


def _parse_version(s) -> tuple | None:
    """Parse 'MAJOR.MINOR.PATCH' into an int tuple; ignore any pre-release/build
    suffix. Return None on anything malformed (never raises)."""
    try:
        s = _strip_v(s)
        for sep in ("-", "+", " "):
            if sep in s:
                s = s.split(sep, 1)[0]
        if not s:
            return None
        out = []
        for part in s.split("."):
            if not part.isdigit():
                return None
            out.append(int(part))
        return tuple(out) if out else None
    except Exception:
        return None


def _is_newer(remote: str, local: str) -> bool:
    r = _parse_version(remote)
    lo = _parse_version(local)
    if r is None or lo is None:
        return False
    return r > lo


def _fetch_latest_tag(url: str, timeout: float) -> str | None:
    """Best-effort GET of releases/latest; returns the raw tag_name or None."""
    req = urllib.request.Request(url, headers={"User-Agent": _UA_CHECK})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("tag_name")


def notify_if_update_available(current: str, repo: str = _REPO) -> None:
    """Print ONE stderr line if a newer release exists. Fail-silent on all
    errors; hits the network at most once per 24h; honors FRAMESEER_NO_UPDATE_CHECK."""
    try:
        if _optout():
            return
        now = time.time()
        cached = _read_cache()
        latest = cached.get("latest_version")
        fresh = (now - float(cached.get("last_check_epoch", 0) or 0)) < _CACHE_TTL
        if not fresh:
            fetched = None
            try:
                raw = _fetch_latest_tag(_LATEST_API % repo, _CHECK_TIMEOUT)
                fetched = _strip_v(raw) if raw else None
            except Exception:
                fetched = None
            if fetched:
                latest = fetched
            _write_cache(now, latest)
        if latest and _is_newer(latest, _strip_v(current)):
            sys.stderr.write(
                f">> A new version of {_NAME} is available: v{_strip_v(latest)} "
                f"(you have {_strip_v(current)}) — {_RELEASES_PAGE % repo}\n"
            )
    except Exception:
        return
