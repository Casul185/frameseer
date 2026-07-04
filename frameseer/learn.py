"""Frameseer's learning/refinement core — honest before/after judging and
single-lever next-step proposals.

Design stance: be skeptical. One before/after pair is a single scene and weak
evidence. A change only "helps" if it clears an honest noise floor on BOTH a
relative and an absolute basis. Never count a change within noise as a win.

Pure stdlib. Does not raise.
"""

from __future__ import annotations

from datetime import datetime

from . import voice
from .models import RecommendationProfile, SessionMetrics, Tweak


# --- noise discipline ------------------------------------------------------
# A change is only "real" if it moves a metric by BOTH >= this fraction AND
# >= this many absolute fps. Same discipline applied to avg and 1% low.
_NOISE_PCT = 0.05      # >= 5%
_NOISE_FPS = 3.0       # >= 3 fps

# Quality ladders used for "one step down" reasoning.
_LADDER = ["Epic", "Ultra", "Very High", "High", "Medium", "Low", "Off"]
_FSR_LADDER = ["Off", "Quality", "Balanced", "Performance", "Ultra Performance"]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _improved(before: float, after: float) -> bool:
    """True only if `after` beats `before` past the honest noise floor."""
    delta = after - before
    if before <= 0:
        return delta >= _NOISE_FPS
    return delta >= _NOISE_FPS and (delta / before) >= _NOISE_PCT


def _regressed(before: float, after: float) -> bool:
    """True only if `after` is worse than `before` past the noise floor."""
    delta = after - before
    if before <= 0:
        return False
    return delta <= -_NOISE_FPS and (delta / before) <= -_NOISE_PCT


def judge_tweak(before: SessionMetrics, after: SessionMetrics) -> tuple[str, str]:
    """Judge a single before/after pair on avg_fps AND p1_low_fps.

    Returns (status, delta_str) where status is one of:
      "helped"   — improvement past the noise floor on avg or 1% low
      "no_help"  — change is within measurement noise
      "reverted" — clear regression past the noise floor

    The verdict is deliberately conservative: a single before/after pair is one
    scene and weak evidence, so the delta string says so.
    """
    d_avg = after.avg_fps - before.avg_fps
    d_p1 = after.p1_low_fps - before.p1_low_fps

    weak = " (single before/after scene — weak evidence; confirm across runs)"

    avg_up = _improved(before.avg_fps, after.avg_fps)
    p1_up = _improved(before.p1_low_fps, after.p1_low_fps)
    avg_down = _regressed(before.avg_fps, after.avg_fps)
    p1_down = _regressed(before.p1_low_fps, after.p1_low_fps)

    if avg_up or p1_up:
        return ("helped",
                f"avg {d_avg:+.1f} fps / 1% {d_p1:+.1f} fps" + weak)
    if avg_down or p1_down:
        return ("reverted",
                f"regressed avg {d_avg:.1f} / 1% {d_p1:.1f}; revert recommended"
                + weak)
    return ("no_help",
            f"within measurement noise (avg Δ{d_avg:.1f}, 1% Δ{d_p1:.1f} fps)"
            " — scene differences could explain this" + weak)


# --- value-ladder helpers --------------------------------------------------

def _step_down(value: str) -> str:
    """One quality step lower, best effort."""
    if value in _LADDER:
        i = _LADDER.index(value)
        return _LADDER[i + 1] if i + 1 < len(_LADDER) else value
    return "Low"


def _fsr_more(value: str | None) -> str:
    """Enable upscaling, or step it more aggressive."""
    if not value:
        return "Quality"
    v = value.strip()
    low = v.lower()
    if low in ("off", "disabled", "none", "native"):
        return "Quality"
    if v in _FSR_LADDER:
        i = _FSR_LADDER.index(v)
        return _FSR_LADDER[i + 1] if i + 1 < len(_FSR_LADDER) else v
    return "Balanced"


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _pick_lever(candidates, tried_failed, pending, skipped):
    """Choose the first candidate that hasn't already failed.

    candidates: list of (setting, to_val, rationale).
    Returns (chosen_or_None, await_note_or_None).
      - skips settings previously tried-and-failed (records a skip note)
      - if the top still-viable lever has a pending change, holds rather than
        oscillating, returning (None, "awaiting result ...").
    """
    for name, to_val, rationale in candidates:
        if name in tried_failed:
            skipped.append(
                f"Not re-recommending {name}: a prior attempt was within "
                "noise / regressed."
            )
            continue
        if name in pending:
            return None, f"awaiting result of the pending {name} change."
        return (name, to_val, rationale), None
    return None, None


def analyze(
    profile: RecommendationProfile,
    sessions: list[SessionMetrics],
    tweaks: list[tuple[int, Tweak]],
) -> dict:
    """Diagnose current performance and propose the single most useful next
    tweak. Never raises.

    Returns: {comparison, confidence, diagnosis, proposed_tweak, notes}.
    """
    honesty = (
        "Scenes differ; a single session is weak evidence. Confirm a tweak "
        "across 2-3 sessions before trusting it. Never count a change within "
        "noise as a win."
    )

    # --- select usable sessions -------------------------------------------
    ok_sessions = [s for s in (sessions or []) if getattr(s, "ok", False)]
    if not ok_sessions:
        return {
            "comparison": "",
            "confidence": "none",
            "diagnosis": "No measured sessions yet.",
            "proposed_tweak": None,
            "notes": ["No measured sessions yet — measure a session first.",
                      honesty],
        }

    tagged = [s for s in ok_sessions if s.profile_version == profile.version]
    use = tagged if tagged else ok_sessions

    n = len(use)
    avg = _mean([s.avg_fps for s in use])
    p1 = _mean([s.p1_low_fps for s in use])

    target = profile.target_fps or 0
    p1_target = 0.66 * target

    comparison = (
        f"targeted {target} avg / ~{p1_target:.0f} 1%-low (heuristic ~0.66x "
        f"avg); measured {avg:.0f} avg / {p1:.0f} 1%-low over {n} session(s)"
    )

    confidence = voice.low_confidence(n)

    # --- prior-tweak state for this version -------------------------------
    ver_tweaks = [t for (v, t) in (tweaks or []) if v == profile.version]
    tried_failed = {
        t.setting for t in ver_tweaks if t.status in ("no_help", "reverted")
    }
    # most-recent status per setting (later entries win) -> pending set
    last_status: dict[str, str] = {}
    for t in ver_tweaks:
        if t.setting:
            last_status[t.setting] = t.status
    pending = {name for name, st in last_status.items() if st == "pending"}

    settings_map = {s.name: s.value for s in profile.settings}
    on_hdd = "hdd" in (profile.basis or "").lower()

    notes: list[str] = [honesty]
    if confidence:
        notes.append(confidence)
    skipped: list[str] = []

    ratio = (p1 / avg) if avg > 0 else 1.0

    proposed = None
    await_note = None

    # --- diagnosis & single-lever proposal --------------------------------
    if target and avg >= target and p1 >= p1_target:
        diagnosis = "Meeting target — hold this profile."
        if profile.settings:
            notes.append(
                f"Optional: with headroom to spare you could raise one setting "
                f"(e.g. {profile.settings[0].name}) for fidelity — not required "
                f"to hold {target} fps."
            )

    elif ratio < 0.6:
        hdd = (" Your install appears to be on an HDD, which makes streaming "
               "stalls worse.") if on_hdd else ""
        diagnosis = (
            f"1% lows ({p1:.0f}) are low relative to avg ({avg:.0f}) — frametime "
            f"spikes / stutter. Likely VRAM / texture-streaming or shadow "
            f"streaming." + hdd
        )
        candidates = [
            ("Texture Quality",
             _step_down(settings_map.get("Texture Quality", "High")),
             "1% lows lag the average — texture streaming is likely thrashing "
             "VRAM; drop Texture Quality one step to shrink the working set."),
            ("Shadows",
             _step_down(settings_map.get("Shadows", "High")),
             "Shadow-map streaming can cause hitches; lower Shadows one step to "
             "steady frametimes."),
            ("View Distance",
             _step_down(settings_map.get("View Distance", "High")),
             "Streaming distant geometry can stall; pull View Distance back one "
             "step."),
        ]
        proposed, await_note = _pick_lever(candidates, tried_failed, pending, skipped)

    else:
        diagnosis = (
            f"avg ({avg:.0f}) is below target ({target}) with consistent "
            f"frametimes — GPU-bound. Reducing GPU-heavy effects should lift the "
            f"average."
        )
        candidates = [
            ("Volumetrics", "Low",
             "Volumetric fog/clouds are expensive per-frame; set to Low for a "
             "broad GPU win."),
            ("Shadows",
             _step_down(settings_map.get("Shadows", "High")),
             "Shadows are a heavy GPU cost; one step down recovers frames with "
             "little visible loss."),
            ("FSR", _fsr_more(settings_map.get("FSR")),
             "Enable / raise upscaling (FSR) — render at lower internal "
             "resolution for a near-linear GPU win."),
        ]
        rt_val = settings_map.get("Ray Tracing")
        if rt_val and rt_val.strip().lower() not in ("off", "disabled", "none"):
            candidates.append(
                ("Ray Tracing", "Off",
                 "Ray tracing is the single biggest GPU sink; turning it Off "
                 "frees the most headroom.")
            )
        proposed, await_note = _pick_lever(candidates, tried_failed, pending, skipped)

    # --- build proposed Tweak ---------------------------------------------
    proposed_tweak = None
    if proposed is not None:
        name, to_val, rationale = proposed
        proposed_tweak = Tweak(
            key=profile.key,
            setting=name,
            from_val=settings_map.get(name, "?"),
            to_val=to_val,
            rationale=rationale,
            status="pending",
            created_at=_now(),
        )

    if await_note:
        notes.append(await_note)
    notes.extend(skipped)

    return {
        "comparison": comparison,
        "confidence": confidence,
        "diagnosis": diagnosis,
        "proposed_tweak": proposed_tweak,
        "notes": notes,
    }
