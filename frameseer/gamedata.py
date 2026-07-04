"""Game resolution + PCGamingWiki fact fetching (read-only network + cache).

Public surface:
    resolve_game(appid_or_name, conn=None) -> GameInfo
    fetch_game_data(game, conn=None, force=False) -> GameData

PCGamingWiki is the primary (and only reliable) data source. CYRI / System
Requirements Lab is attempted strictly best-effort and is expected to fail
(its detection flow is ActiveX/JS and not scrapable), so it never blocks or
raises. fetch_game_data never raises: on PCGW failure it returns a GameData
with source="error".

Stdlib only.
"""

from __future__ import annotations

import os
import re
import urllib.parse
from datetime import datetime, timezone

from .config import PCGW_API, PCGW_APPID
from .models import GameData, GameInfo
from .util import (
    api_url, drive_media_type, http_final_url, http_get, http_json,
    slug, steam_appmanifest,
)


# ---------------------------------------------------------------------------
# Title resolution
# ---------------------------------------------------------------------------
def _title_from_appid(app_id: int) -> str:
    """Resolve a Steam app id to a PCGW page title via the appid redirect.

    http_final_url follows the redirect to e.g. ".../wiki/Cruelty_Squad";
    the title is the last path segment, unquoted, underscores -> spaces.
    Returns "" on any failure.
    """
    try:
        final = http_final_url(f"{PCGW_APPID}?appid={app_id}")
    except Exception:
        return ""
    seg = final.rstrip("/").split("/")[-1]
    seg = urllib.parse.unquote(seg)
    return seg.replace("_", " ").strip()


def resolve_game(appid_or_name, conn=None) -> GameInfo:
    """Resolve a Steam app id (digits) or a free-text name to a GameInfo."""
    raw = str(appid_or_name).strip()

    if raw.isdigit():
        app_id = int(raw)
        title = _title_from_appid(app_id)
        gi = GameInfo(key=str(app_id), app_id=app_id, title=title)
        # Best-effort local install discovery via Steam appmanifest.
        try:
            man = steam_appmanifest(app_id)
        except Exception:
            man = None
        if man and man.get("install_path"):
            path = man["install_path"]
            gi.install_dir = path
            gi.drive = os.path.splitdrive(path)[0]          # e.g. "F:"
            gi.media_type = drive_media_type(path)
            if not gi.title and man.get("name"):
                gi.title = man["name"]
    else:
        gi = GameInfo(key=slug(raw), app_id=0, title=raw)

    if conn is not None:
        try:
            from .db import upsert_game
            upsert_game(conn, gi)
        except Exception:
            pass
    return gi


# ---------------------------------------------------------------------------
# Lightweight wikitext helpers
# ---------------------------------------------------------------------------
def _clean(s: str) -> str:
    """Lightly strip wiki/HTML markup, keeping human-readable link text."""
    if not s:
        return ""
    # references
    s = re.sub(r"<ref[^>]*?/>", "", s, flags=re.I)
    s = re.sub(r"<ref[^>]*?>.*?</ref>", "", s, flags=re.I | re.S)
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    # [[target|text]] -> text ; [[target]] -> target
    s = re.sub(r"\[\[[^\]\|]*\|([^\]]*)\]\]", r"\1", s)
    s = re.sub(r"\[\[([^\]]*)\]\]", r"\1", s)
    # {{p|userprofile}} style path tokens -> %userprofile%
    s = re.sub(r"\{\{\s*p\s*\|\s*([^}|]+?)\s*\}\}", r"%\1%", s, flags=re.I)
    # bold / italic
    s = re.sub(r"'''?", "", s)
    # line breaks
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    # any remaining tags
    s = re.sub(r"<[^>]+>", "", s)
    # leftover stray template braces
    s = s.replace("{{", "").replace("}}", "")
    return re.sub(r"\s+", " ", s).strip()


def _split_params(inner: str) -> list[str]:
    """Split template inner text on top-level '|' (ignoring nested {{}}/[[]])."""
    parts: list[str] = []
    buf: list[str] = []
    depth_b = depth_l = 0
    i, n = 0, len(inner)
    while i < n:
        two = inner[i:i + 2]
        if two == "{{":
            depth_b += 1; buf.append(two); i += 2; continue
        if two == "}}":
            depth_b = max(0, depth_b - 1); buf.append(two); i += 2; continue
        if two == "[[":
            depth_l += 1; buf.append(two); i += 2; continue
        if two == "]]":
            depth_l = max(0, depth_l - 1); buf.append(two); i += 2; continue
        c = inner[i]
        if c == "|" and depth_b == 0 and depth_l == 0:
            parts.append("".join(buf)); buf = []; i += 1; continue
        buf.append(c); i += 1
    parts.append("".join(buf))
    return parts


def _find_templates(text: str, name: str) -> list[list[str]]:
    """Return a list of param-lists for every {{name ...}} template found.

    The first element of each param-list is the template name itself; the
    remainder are its positional/named arguments (unsplit on '=').
    """
    results: list[list[str]] = []
    needle = ("{{" + name).lower()
    tl = text.lower()
    idx = 0
    while True:
        pos = tl.find(needle, idx)
        if pos == -1:
            break
        after = pos + len(needle)
        # require a boundary char so "{{System requirements" doesn't match
        # something like "{{System requirementsfoo".
        if after < len(text) and text[after] not in "|}\n \t\r":
            idx = pos + 2
            continue
        # balanced scan for the matching "}}"
        depth = 0
        i = pos
        end = None
        while i < len(text) - 1:
            two = text[i:i + 2]
            if two == "{{":
                depth += 1; i += 2; continue
            if two == "}}":
                depth -= 1; i += 2
                if depth == 0:
                    end = i
                    break
                continue
            i += 1
        if end is None:
            break
        inner = text[pos + 2:end - 2]
        results.append(_split_params(inner))
        idx = end
    return results


def _named_params(parts: list[str]) -> dict:
    """Convert a param-list (skipping the name) into {key: value}."""
    out: dict = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _os_value(params: dict, prefix: str) -> str:
    """Combine OSfamily + min/recOS, prefixing the family when OS is bare."""
    fam = _clean(params.get("OSfamily", ""))
    osv = _clean(params.get(prefix + "OS", ""))
    if fam and osv and fam.lower() not in osv.lower():
        return f"{fam} {osv}"
    return osv or fam


def _build_req(params: dict, prefix: str) -> dict:
    """Build a {os,cpu,ram,hd,gpu,vram} dict, omitting empty values."""
    fields = {
        "os": _os_value(params, prefix),
        "cpu": _clean(params.get(prefix + "CPU", "")),
        "ram": _clean(params.get(prefix + "RAM", "")),
        "hd": _clean(params.get(prefix + "HD", "")),
        "gpu": _clean(params.get(prefix + "GPU", "")),
        "vram": _clean(params.get(prefix + "VRAM", "")),
    }
    return {k: v for k, v in fields.items() if v}


# ---------------------------------------------------------------------------
# Wikitext fetch + parse
# ---------------------------------------------------------------------------
def _fetch_wikitext(page: str) -> str:
    """Fetch raw wikitext for a page (one request). Returns "" if missing."""
    url = api_url(PCGW_API, {
        "action": "query",
        "prop": "revisions",
        "rvprop": "content",
        "rvslots": "main",
        "titles": page,
        "redirects": "1",
        "format": "json",
        "formatversion": "2",
    })
    data = http_json(url)
    pages = (data.get("query", {}) or {}).get("pages", []) or []
    if not pages:
        return ""
    pg = pages[0]
    if pg.get("missing"):
        return ""
    revs = pg.get("revisions") or []
    if not revs:
        return ""
    slots = (revs[0].get("slots") or {}).get("main") or {}
    return slots.get("content", "") or ""


def _parse_config_locations(text: str) -> list[str]:
    """Collect Windows config paths from {{Game data/config|Windows|<path>}}."""
    locs: list[str] = []
    for parts in _find_templates(text, "Game data/config"):
        args = parts[1:]
        if not args:
            continue
        if args[0].strip().lower() != "windows":
            continue
        for raw in args[1:]:
            val = _clean(raw)
            if val:
                locs.append(val)
    return locs


def _try_cyri(title: str) -> str:
    """Best-effort CYRI reachability probe. Always returns a status string,
    never raises and never blocks for long."""
    try:
        url = ("https://www.systemrequirementslab.com/cyri/requirements/"
               + urllib.parse.quote(slug(title)) + "/")
        http_get(url, timeout=6.0)
        # Even on HTTP 200 the real requirements come from an ActiveX/JS
        # detection flow that we cannot drive, so the page is not scrapable.
        return "CYRI unavailable (ActiveX/JS detection flow; not scrapable)"
    except Exception:
        return "CYRI unavailable (ActiveX/JS detection flow; not scrapable)"


def fetch_game_data(game: GameInfo, conn=None, force=False) -> GameData:
    """Fetch (or load from cache) per-game facts from PCGamingWiki."""
    key = game.key or (str(game.app_id) if game.app_id else slug(game.title))

    # ---- cache ----
    if conn is not None and not force:
        try:
            from .db import get_game_data
            cached = get_game_data(conn, key)
        except Exception:
            cached = None
        if cached is not None:
            cached.source = "cache"
            return cached

    # ---- determine page name ----
    page = game.title.strip()
    if not page and game.app_id:
        page = _title_from_appid(game.app_id)

    try:
        if not page:
            raise ValueError("no page title to query")

        text = _fetch_wikitext(page)
        if not text:
            raise ValueError(f"PCGamingWiki page not found: {page!r}")

        gd = GameData(
            key=key,
            title=page,
            pcgw_page=page,
            source="pcgamingwiki",
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

        sysreq = _find_templates(text, "System requirements")
        if sysreq:
            params = _named_params(sysreq[0])
            gd.min_req = _build_req(params, "min")
            gd.rec_req = _build_req(params, "rec")
            notes = _clean(params.get("notes", "")) or _clean(params.get("minnotes", ""))
            if notes:
                gd.notes = notes

        gd.config_locations = _parse_config_locations(text)

        # CYRI secondary — strictly best-effort.
        gd.cyri_status = _try_cyri(page)

    except Exception as exc:  # never raise; degrade gracefully
        gd = GameData(
            key=key,
            title=page or game.title,
            pcgw_page=page,
            source="error",
            notes=str(exc),
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )
        return gd

    if conn is not None:
        try:
            from .db import save_game_data
            save_game_data(conn, gd)
        except Exception:
            pass
    return gd
