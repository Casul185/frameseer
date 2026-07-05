"""Frameseer command-line interface — `python -m frameseer <command>`.

Frameseer is an ADVISOR: she reads the machine, recommends settings, measures real
sessions, and learns from results. She never edits a game's config or driver
settings; the operator applies changes in the menus.

Commands: hw, games, fetch, recommend, measure, learn, show, report.
Each command opens its own db.connect(). Nothing here crashes on a bad arg —
on failure it prints a helpful message. Stdlib only.
"""

from __future__ import annotations

import argparse
import sys

# Make sure unicode in Frameseer's voice survives a cp1252 console.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from . import (
    __version__, db, gamedata, hardware, learn, measure, recommend, telemetry,
    voice,
)
from .models import GameInfo


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def resolve(conn, arg: str) -> GameInfo:
    """Resolve a CLI argument to a GameInfo.

    If the arg already names a stored game (its key), reuse that record;
    otherwise treat a digit string as a Steam app id and anything else as a
    free-text title, delegating to gamedata.resolve_game (which also persists).
    """
    arg = str(arg).strip()
    existing = db.get_game(conn, arg)
    if existing is not None:
        return existing
    return gamedata.resolve_game(arg, conn)


def _hz(v) -> str:
    return f"{v}" if v else "?"


def _fps_cell(x) -> str:
    try:
        return f"{float(x):.1f}"
    except (TypeError, ValueError):
        return "?"


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------
def cmd_hw(args) -> int:
    with db.connect() as conn:
        hw = hardware.load_or_detect(conn)
    print(voice.opener("hardware"))
    print()
    vram = f"{hw.gpu_vram_gb:.1f} GB" if hw.gpu_vram_gb else "VRAM unknown"
    boost = f" / boost {hw.cpu_boost_mhz} MHz" if hw.cpu_boost_mhz else ""
    cores = f"{hw.cpu_cores}c/{hw.cpu_threads}t" if (hw.cpu_cores or hw.cpu_threads) else "cores ?"
    base = f"{hw.cpu_base_mhz} MHz base" if hw.cpu_base_mhz else "base ?"
    adren = f" (Adrenalin {hw.gpu_adrenalin})" if hw.gpu_adrenalin else ""
    ram = f"{hw.ram_total_gb} GB" if hw.ram_total_gb else "RAM unknown"
    if hw.ram_speed_mts:
        ram += f" @ {hw.ram_speed_mts} MT/s"
    disp = (f"{hw.display_w}x{hw.display_h}@{_hz(hw.display_hz)}Hz"
            if (hw.display_w and hw.display_h) else "display unknown")

    print(f"  CPU      : {hw.cpu_model or 'unknown'} ({cores}, {base}{boost})")
    print(f"  GPU      : {hw.gpu_model or 'unknown'} — {vram}{adren}")
    print(f"  Driver   : {hw.gpu_driver or 'unknown'}")
    print(f"  RAM      : {ram}")
    print(f"  Display  : {disp}")
    if hw.detected_at:
        print(f"  Detected : {hw.detected_at}")
    if hw.notes:
        print("\n  Notes (honest gaps):")
        for n in hw.notes:
            print(f"    - {n}")
    return 0


def cmd_games(args) -> int:
    with db.connect() as conn:
        games = db.list_games(conn)
    if not games:
        print("No games known yet. Try: python -m frameseer fetch <appid|name>")
        return 0
    print(f"{'KEY':<16} | {'TITLE':<40} | DRIVE/MEDIA")
    print("-" * 78)
    for g in games:
        media = " ".join(x for x in (g.drive, g.media_type) if x) or "-"
        print(f"{g.key:<16} | {(g.title or '?'):<40} | {media}")
    return 0


def cmd_fetch(args) -> int:
    with db.connect() as conn:
        g = resolve(conn, args.game)
        d = gamedata.fetch_game_data(g, conn)
    print(f"Title   : {d.title or g.title or '?'}")
    print(f"Source  : {d.source or '?'}")
    if d.source == "error":
        print(f"Note    : {d.notes}")
        return 0
    print(f"Min req : {d.min_req or '(none listed)'}")
    print(f"Rec req : {d.rec_req or '(none listed)'}")
    if d.config_locations:
        print("Config locations:")
        for loc in d.config_locations:
            print(f"  - {loc}")
    else:
        print("Config locations: (none found)")
    print(f"CYRI    : {d.cyri_status or '(not attempted)'}")
    return 0


def cmd_recommend(args) -> int:
    with db.connect() as conn:
        g = resolve(conn, args.game)
        hw = hardware.load_or_detect(conn)
        d = db.get_game_data(conn, g.key) or gamedata.fetch_game_data(g, conn)
        if getattr(d, "source", "") == "error":
            d = None  # recommend from hardware alone; engine says so in basis
        p = recommend.recommend(hw, g, d)
        v = db.save_profile(conn, p)
    print(voice.opener("recommend"))
    print(f"\n{g.title or g.key} — profile v{v}")
    print(f"Target: {p.target_w}x{p.target_h}@{_hz(p.target_hz)}Hz, "
          f"{p.target_fps} fps")
    print("\nSettings:")
    for s in p.settings:
        print(f"  {s.name} -> {s.value}")
        print(f"      :: {s.rationale}")
    if p.basis:
        print(f"\nBasis: {p.basis}")
    return 0


def cmd_measure(args) -> int:
    with db.connect() as conn:
        g = resolve(conn, args.game)
        proc = args.process
        if not proc and g.install_dir:
            proc = measure.running_game_process(g.install_dir)
        if not proc:
            print(f"No running game process found for {g.title or g.key}; "
                  f"pass --process <exe> while the game is running.")
            return 0
        latest = db.get_latest_profile(conn, g.key)
        sm = measure.capture(
            proc,
            seconds=args.secs or 30,
            key=g.key,
            profile_version=latest.version if latest else 0,
            scene_note=args.scene or "",
        )
        db.save_session(conn, sm)
    print(voice.opener("measure"))
    print(f"\n{g.title or g.key} — process {sm.process_name}"
          f" (profile v{sm.profile_version})")
    if sm.ok:
        print(f"  avg fps     : {sm.avg_fps:.1f}")
        print(f"  1% low      : {sm.p1_low_fps:.1f}")
        print(f"  0.1% low    : {sm.p01_low_fps:.1f}")
        print(f"  frametime   : {sm.frametime_ms_mean:.2f} ms "
              f"(stddev {sm.frametime_ms_stddev:.2f})")
        print(f"  frames      : {sm.frames} over {sm.duration_s:.1f} s")
        if sm.scene_note:
            print(f"  scene       : {sm.scene_note}")
        print("\n  " + voice.low_confidence(1))
    else:
        print(f"  capture failed: {sm.error}")
    return 0


def cmd_learn(args) -> int:
    with db.connect() as conn:
        g = resolve(conn, args.game)
        p = db.get_latest_profile(conn, g.key)
        if p is None:
            print("No profile yet; run recommend first.")
            return 0
        sessions = db.get_sessions(conn, g.key)
        tweaks = db.get_tweaks(conn, g.key)
        r = learn.analyze(p, sessions, tweaks)

        proposed = r.get("proposed_tweak")
        if proposed is not None:
            # Avoid duplicating an identical still-pending tweak.
            dup = any(
                t.status == "pending"
                and t.setting == proposed.setting
                and t.to_val == proposed.to_val
                for (_id, t) in tweaks
            )
            if not dup:
                db.save_tweak(conn, proposed)

    print(voice.opener("learn"))
    print()
    if r.get("comparison"):
        print(f"Comparison : {r['comparison']}")
    if r.get("confidence"):
        print(f"Confidence : {r['confidence']}")
    print(f"Diagnosis  : {r.get('diagnosis', '')}")
    if proposed is not None:
        print("\nProposed tweak (tracked, pending — apply in-game yourself):")
        print(f"  {proposed.setting}: {proposed.from_val} -> {proposed.to_val}")
        print(f"      :: {proposed.rationale}")
    notes = r.get("notes") or []
    if notes:
        print("\nNotes:")
        for n in notes:
            print(f"  - {n}")
    return 0


def cmd_show(args) -> int:
    with db.connect() as conn:
        g = resolve(conn, args.game)
        p = db.get_latest_profile(conn, g.key)
        sessions = db.get_sessions(conn, g.key)
        tweaks = db.get_tweaks(conn, g.key)

    print(f"Game   : {g.title or '?'} (key {g.key}, app_id {g.app_id or '-'})")
    media = " ".join(x for x in (g.drive, g.media_type) if x) or "-"
    print(f"Install: {g.install_dir or '-'}  [{media}]")

    print("\nLatest profile:")
    if p is None:
        print("  (none — run recommend)")
    else:
        print(f"  v{p.version} — target {p.target_w}x{p.target_h}@"
              f"{_hz(p.target_hz)}Hz, {p.target_fps} fps, "
              f"{len(p.settings)} settings")

    ok = [s for s in sessions if getattr(s, "ok", False)]
    print(f"\nSession history ({len(ok)} ok / {len(sessions)} total):")
    if ok:
        print(f"  {'CAPTURED_AT':<21} | {'AVG':>6} | {'1%':>6} | {'0.1%':>6}")
        print("  " + "-" * 48)
        for s in ok:
            print(f"  {(s.captured_at or '?'):<21} | "
                  f"{_fps_cell(s.avg_fps):>6} | "
                  f"{_fps_cell(s.p1_low_fps):>6} | "
                  f"{_fps_cell(s.p01_low_fps):>6}")
    else:
        print("  (no successful captures yet)")

    pending = [(i, t) for (i, t) in tweaks if t.status == "pending"]
    print(f"\nPending tweaks ({len(pending)}):")
    if pending:
        for _id, t in pending:
            print(f"  - {t.setting}: {t.from_val} -> {t.to_val}")
    else:
        print("  (none)")
    return 0


def cmd_report(args) -> int:
    with db.connect() as conn:
        g = resolve(conn, args.game)
        p = db.get_latest_profile(conn, g.key)
        sessions = db.get_sessions(conn, g.key)
    payload = telemetry.build_game_summary(g, p, sessions)
    ok = telemetry.TelemetryReporter().report(payload)
    if ok:
        print("sent")
    else:
        print("telemetry disabled/offline — payload logged (TELEMETRY-PAYLOAD)")
    return 0


# ---------------------------------------------------------------------------
# argument parsing
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="frameseer",
        description="Frameseer — game performance advisor (recommend, measure, "
                    "learn). She advises; you apply changes in-game.",
    )
    p.add_argument("--version", action="version",
                   version=f"Frameseer {__version__}")
    sub = p.add_subparsers(dest="command")

    sub.add_parser("hw", help="read and show this machine's hardware")
    sub.add_parser("games", help="list known games")

    sp = sub.add_parser("fetch", help="fetch per-game facts (PCGamingWiki)")
    sp.add_argument("game", help="Steam app id or game name")

    sp = sub.add_parser("recommend", help="recommend a settings profile")
    sp.add_argument("game", help="Steam app id or game name")

    sp = sub.add_parser("measure", help="measure a running game with PresentMon")
    sp.add_argument("game", help="Steam app id or game name")
    sp.add_argument("--secs", type=int, default=30, help="capture seconds (30)")
    sp.add_argument("--process", default="", help="game exe name (if not auto)")
    sp.add_argument("--scene", default="", help="scene note (confound tag)")

    sp = sub.add_parser("learn", help="analyze sessions, propose a next tweak")
    sp.add_argument("game", help="Steam app id or game name")

    sp = sub.add_parser("show", help="show game, profile, sessions, tweaks")
    sp.add_argument("game", help="Steam app id or game name")

    sp = sub.add_parser("report", help="push a summary to a telemetry endpoint (optional)")
    sp.add_argument("game", help="Steam app id or game name")

    return p


_DISPATCH = {
    "hw": cmd_hw,
    "games": cmd_games,
    "fetch": cmd_fetch,
    "recommend": cmd_recommend,
    "measure": cmd_measure,
    "learn": cmd_learn,
    "show": cmd_show,
    "report": cmd_report,
}


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        print(voice.GREETING)
        parser.print_help()
        return 0
    # Passive, best-effort update notice (not on --help/--version, which argparse
    # handles before we get here). Fail-silent; never delays the real command past 2s.
    from . import update_check
    update_check.notify_if_update_available(__version__)
    handler = _DISPATCH.get(args.command)
    if handler is None:
        parser.print_help()
        return 0
    try:
        return handler(args)
    except Exception as exc:  # never crash on a bad arg / unexpected failure
        print(f"Frameseer could not complete '{args.command}': {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
