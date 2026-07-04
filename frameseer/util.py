"""Shared helpers: HTTP (cached), Steam appmanifest, drive media type, math."""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import winreg
except ImportError:  # non-Windows: Steam helpers degrade to None/[] gracefully
    winreg = None

from .config import USER_AGENT


# ---- HTTP -----------------------------------------------------------------
def http_get(url: str, timeout: float = 25.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def http_final_url(url: str, timeout: float = 25.0) -> str:
    """Follow redirects and return the final URL (same-host)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.geturl()


def http_json(url: str, timeout: float = 25.0) -> dict:
    return json.loads(http_get(url, timeout).decode("utf-8", "replace"))


def api_url(base: str, params: dict) -> str:
    return base + "?" + urllib.parse.urlencode(params)


# ---- Steam ----------------------------------------------------------------
def _steam_path() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            return str(winreg.QueryValueEx(k, "SteamPath")[0])
    except Exception:
        return None


def steam_library_dirs() -> list[str]:
    out: list[str] = []
    sp = _steam_path()
    if not sp:
        return out
    main = os.path.join(sp, "steamapps")
    out.append(main)
    vdf = os.path.join(main, "libraryfolders.vdf")
    try:
        txt = Path(vdf).read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r'"path"\s*"([^"]*)"', txt):
            out.append(os.path.join(m.group(1).replace("\\\\", "\\"), "steamapps"))
    except Exception:
        pass
    # de-dup preserving order
    seen, uniq = set(), []
    for d in out:
        dl = d.lower()
        if dl not in seen:
            seen.add(dl); uniq.append(d)
    return uniq


def steam_appmanifest(app_id: int) -> dict | None:
    """Return {name, installdir, install_path, library} for an app id, or None."""
    for sa in steam_library_dirs():
        acf = os.path.join(sa, f"appmanifest_{app_id}.acf")
        if os.path.isfile(acf):
            try:
                txt = Path(acf).read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            name = (re.search(r'"name"\s*"([^"]*)"', txt) or [None, ""])[1]
            installdir = (re.search(r'"installdir"\s*"([^"]*)"', txt) or [None, ""])[1]
            full = os.path.join(sa, "common", installdir) if installdir else ""
            return {"name": name, "installdir": installdir,
                    "install_path": full, "library": sa}
    return None


# ---- Storage media type ---------------------------------------------------
def drive_media_type(path: str) -> str:
    """Best-effort media type (NVMe SSD / SATA SSD / HDD) for a path's drive."""
    if not path:
        return "unknown"
    drive = os.path.splitdrive(os.path.abspath(path))[0].rstrip(":")  # "F"
    if not drive:
        return "unknown"
    ps = (
        f"$p=Get-Partition -DriveLetter {drive} -EA SilentlyContinue;"
        "if($p){$d=Get-PhysicalDisk | Where-Object DeviceId -eq $p.DiskNumber;"
        "if($d){\"$($d.BusType)|$($d.MediaType)\"}}"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
    except Exception:
        return "unknown"
    if "|" not in out:
        return "unknown"
    bus, media = out.split("|", 1)
    bus, media = bus.strip().lower(), media.strip().lower()
    if "ssd" in media and "nvme" in bus:
        return "NVMe SSD"
    if "ssd" in media:
        return "SATA SSD"
    if "hdd" in media:
        return "HDD"
    return media or "unknown"


# ---- math / misc ----------------------------------------------------------
def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-") or "game"


def percentile(values_sorted_asc: list[float], pct: float) -> float:
    """Linear-interpolation percentile of an ascending-sorted list."""
    if not values_sorted_asc:
        return 0.0
    if len(values_sorted_asc) == 1:
        return values_sorted_asc[0]
    k = (len(values_sorted_asc) - 1) * pct
    lo = int(k)
    hi = min(lo + 1, len(values_sorted_asc) - 1)
    frac = k - lo
    return values_sorted_asc[lo] * (1 - frac) + values_sorted_asc[hi] * frac
