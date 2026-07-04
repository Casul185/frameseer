"""Frame-time measurement for Frameseer via AMD's bundled PresentMon.

Frameseer is a measurement OBSERVER. Sampling a session means running PresentMon
once against an already-running game and reading the CSV it writes; we never
spawn throttlers, set affinities, or otherwise fight the game-mode daemon. The
game keeps running exactly as it would have.

HONEST LIMITS (read before trusting a number):
  * PresentMon capture requires admin rights + ETW (Event Tracing for Windows).
    Frameseer is expected to be launched elevated; without that, captures fail.
  * It can only see titles that are actively *presenting* frames. UWP, certain
    protected/anti-cheat, or DRM-wrapped titles may emit no rows, and a game
    sitting in a menu / loading screen / launcher presents nothing useful.
  * ONE capture == ONE scene. A 30 s sample of a quiet town is weak evidence
    for a firefight. Treat each SessionMetrics as a single, situated data point;
    confounds live in `scene_note`.
  * Frame pacing here is measured at the present/display boundary, not the GPU's
    internal render time, so it reflects what the player perceives, nothing more.

Nothing in this module raises: every failure path returns a SessionMetrics with
ok=False and a human-readable `error`.
"""

from __future__ import annotations

import csv
import re
import statistics
import subprocess
from datetime import datetime
from pathlib import Path

from .config import CAPTURE_DIR, ensure_dirs, find_presentmon
from .models import SessionMetrics
from .util import percentile

# Frame-time column names, tried in order (matched case-insensitively).
_FRAMETIME_COLUMNS = (
    "msBetweenPresents",
    "MsBetweenPresents",
    "FrameTime",
    "msBetweenDisplayChange",
)
# Process / application column names, tried in order (case-insensitive).
_PROCESS_COLUMNS = ("Application", "ProcessName")


def _ts() -> str:
    """Filesystem-safe timestamp, e.g. 20260627_142530."""
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _find_col(header: list[str], wanted: tuple[str, ...]) -> int:
    """Index of the first `wanted` name found in `header` (case-insensitive), else -1."""
    lower = [h.strip().lower() for h in header]
    for name in wanted:
        try:
            return lower.index(name.lower())
        except ValueError:
            continue
    return -1


def running_game_process(install_dir: str) -> str | None:
    """Name (lowercased exe) of the biggest running process whose image lives
    under `install_dir`, or None.

    "Biggest" = largest working set, used as a heuristic for "the actual game"
    when an install folder spawns helpers/launchers. Observation only.
    """
    if not install_dir:
        return None
    base = str(Path(install_dir)).rstrip("\\/")
    if not base:
        return None
    # Match Path under install_dir (prefix match on the normalized full path),
    # then pick the heaviest by working set and emit its process name.
    ps = (
        "$base = " + _ps_quote(base) + ";"
        "Get-Process | Where-Object { $_.Path } |"
        " Where-Object { $_.Path.ToLower().StartsWith(($base + '\\').ToLower())"
        " -or $_.Path.ToLower() -eq $base.ToLower() } |"
        " Sort-Object WorkingSet64 -Descending |"
        " Select-Object -First 1 -ExpandProperty Path"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
    except Exception:
        return None
    if not out:
        return None
    return Path(out.splitlines()[0].strip()).name.lower() or None


def _ps_quote(s: str) -> str:
    """Single-quote a string for safe PowerShell embedding."""
    return "'" + s.replace("'", "''") + "'"


def parse_presentmon_csv(path: str, process_name: str = "") -> dict:
    """Parse a PresentMon CSV and compute frame metrics.

    Returns a plain dict with the metric fields used by SessionMetrics plus
    ok/error, so a synthetic CSV can be validated without invoking the binary.
    Never raises.
    """
    result = {
        "avg_fps": 0.0,
        "p1_low_fps": 0.0,
        "p01_low_fps": 0.0,
        "frametime_ms_mean": 0.0,
        "frametime_ms_stddev": 0.0,
        "frames": 0,
        "duration_s": 0.0,
        "ok": False,
        "error": "",
    }
    try:
        with open(path, "r", newline="", encoding="utf-8", errors="replace") as f:
            reader = csv.reader(f)
            try:
                header = next(reader)
            except StopIteration:
                result["error"] = "empty CSV (game not presenting / wrong process name / launcher)"
                return result

            ft_idx = _find_col(header, _FRAMETIME_COLUMNS)
            if ft_idx < 0:
                result["error"] = (
                    "frametime column not found in CSV header: "
                    + ", ".join(header[:12])
                )
                return result
            proc_idx = _find_col(header, _PROCESS_COLUMNS)
            want = process_name.strip().lower()

            frametimes: list[float] = []
            for row in reader:
                if not row or len(row) <= ft_idx:
                    continue
                # Optional filtering to the target process, when the column exists.
                if want and proc_idx >= 0 and proc_idx < len(row):
                    if row[proc_idx].strip().lower() != want:
                        continue
                try:
                    ft = float(row[ft_idx])
                except (ValueError, TypeError):
                    continue
                if ft > 0:
                    frametimes.append(ft)
    except FileNotFoundError:
        result["error"] = "CSV not found (PresentMon produced no output)"
        return result
    except Exception as e:  # never raise
        result["error"] = f"CSV parse error: {e}"
        return result

    if not frametimes:
        result["error"] = "no frames captured (game not presenting / wrong process name / launcher)"
        return result

    mean_ft = statistics.fmean(frametimes)
    frametimes.sort()  # ascending; worst (longest) frames at the high end
    result["frametime_ms_mean"] = mean_ft
    result["avg_fps"] = 1000.0 / mean_ft if mean_ft > 0 else 0.0
    # High percentile of frametime == the slow frames == the low FPS.
    p99 = percentile(frametimes, 0.99)
    p999 = percentile(frametimes, 0.999)
    result["p1_low_fps"] = 1000.0 / p99 if p99 > 0 else 0.0
    result["p01_low_fps"] = 1000.0 / p999 if p999 > 0 else 0.0
    result["frametime_ms_stddev"] = (
        statistics.pstdev(frametimes) if len(frametimes) > 1 else 0.0
    )
    result["frames"] = len(frametimes)
    result["duration_s"] = sum(frametimes) / 1000.0
    result["ok"] = True
    return result


def capture(process_name: str, seconds: int = 30, key: str = "",
            profile_version: int = 0, scene_note: str = "") -> SessionMetrics:
    """Observe `process_name` for `seconds` with PresentMon, return SessionMetrics.

    This only *watches* the game; it does not change how the game or the
    game-mode daemon behaves. See module docstring for the (important) limits:
    needs admin + ETW, misses non-presenting / UWP / protected titles, and one
    capture is a single scene (weak evidence on its own).

    Never raises; failures come back as SessionMetrics(ok=False, error=...).
    """
    captured_at = datetime.now().isoformat(timespec="seconds")
    sm = SessionMetrics(
        key=key,
        profile_version=profile_version,
        process_name=process_name,
        scene_note=scene_note,
        captured_at=captured_at,
        ok=False,
    )

    pm = find_presentmon()
    if not pm:
        sm.error = "PresentMon not found"
        return sm

    try:
        ensure_dirs()
    except Exception:
        pass  # best-effort; if CAPTURE_DIR is unwritable we'll fail at run/parse

    safe_key = re.sub(r"[^A-Za-z0-9._-]+", "_", (key or process_name)).strip("_") or "session"
    out_csv = Path(CAPTURE_DIR) / f"{safe_key}_{_ts()}.csv"

    cmd = [
        pm,
        "--process_name", process_name,
        "--output_file", str(out_csv),
        "--timed", str(seconds),
        "--no_console_stats",
        "--stop_existing_session",
    ]

    stderr = ""
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=seconds + 30,
        )
        stderr = (proc.stderr or "").strip()
    except subprocess.TimeoutExpired:
        stderr = "PresentMon timed out"
    except Exception as e:
        stderr = f"failed to launch PresentMon: {e}"

    if not out_csv.is_file():
        sm.error = stderr or "PresentMon produced no CSV (needs admin/ETW; game must be presenting)"
        return sm

    parsed = parse_presentmon_csv(str(out_csv), process_name=process_name)
    sm.ok = parsed["ok"]
    sm.error = parsed["error"]
    sm.avg_fps = parsed["avg_fps"]
    sm.p1_low_fps = parsed["p1_low_fps"]
    sm.p01_low_fps = parsed["p01_low_fps"]
    sm.frametime_ms_mean = parsed["frametime_ms_mean"]
    sm.frametime_ms_stddev = parsed["frametime_ms_stddev"]
    sm.frames = parsed["frames"]
    sm.duration_s = parsed["duration_s"]
    if not sm.ok and not sm.error:
        sm.error = stderr or "unknown capture failure"
    return sm
