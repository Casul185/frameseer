"""Frameseer's voice: warm, knowing, a little eerie, practical.

Counsel, not theatrics. These helpers add a thin layer of character to
operator-facing text without burying the actual numbers/recommendations.
Keep it subtle; the data is the point.
"""

from __future__ import annotations

GREETING = "Frameseer, reading the machine."

# Short openers for different report types. Plain enough to stay useful.
OPENERS = {
    "hardware": "This is the body you've given me to read.",
    "recommend": "Here is where I'd begin. Yours to apply, in the menus.",
    "measure": "I watched the frames. They don't lie, but a single scene can.",
    "learn": "The last change left a trace. Let me read it.",
    "idle": "Nothing playing. I'll wait.",
}


def opener(kind: str) -> str:
    return OPENERS.get(kind, "")


def low_confidence(n_sessions: int) -> str:
    """Honest caveat phrased in-register."""
    if n_sessions <= 1:
        return ("One session is a single glance — scenes differ, so treat this as a "
                "hunch, not a verdict. Play a few more before I trust it.")
    if n_sessions < 3:
        return (f"{n_sessions} sessions in. The pattern is forming but thin; "
                "I'd want a little more before I call it.")
    return ""
