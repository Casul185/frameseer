"""Frameseer — a game performance advisor for Windows.

Frameseer reads this machine's hardware, consults per-game data, and RECOMMENDS
graphics settings tuned to it. She measures real in-game frametimes
(via PresentMon) and refines her counsel over time from logged results.

ADVISOR, NOT AUTO-APPLIER. Frameseer never edits a game's config files or driver
settings. She recommends; the operator applies the change in-game (one menu
visit). This is deliberate: per-game configs differ wildly, auto-editing risks
corrupting saves, and launchers overwrite changes. The loop is
recommend -> measure -> learn -> refine, with a human at the wheel.

Frameseer is an observer, not a throttler: she does not modify running games or
other processes in any way.
"""

from __future__ import annotations

__version__ = "0.1.0"
