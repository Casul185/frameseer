"""Optional outbound-only telemetry for Frameseer (disabled by default).

Frameseer can push a small JSON per-game summary to any HTTP endpoint that
accepts a POST (a personal dashboard, a webhook, ...) and never depends on it.
There is NO inbound listener anywhere — Frameseer only ever speaks outward. If
telemetry is disabled, unreachable, or rejects the request, the payload is
logged locally (marked "TELEMETRY-PAYLOAD" so its schema stays inspectable)
and reporting returns False.

This module never raises. Stdlib only.
"""

from __future__ import annotations

import json
import logging
import urllib.request
from datetime import datetime, timezone

from . import config
from .models import GameInfo, RecommendationProfile, SessionMetrics

log = logging.getLogger("frameseer.telemetry")


def _round1(x) -> float | None:
    """Round to 1 decimal, tolerating None / bad input (returns None)."""
    try:
        if x is None:
            return None
        return round(float(x), 1)
    except (TypeError, ValueError):
        return None


class TelemetryReporter:
    """Push JSON payloads to a configured endpoint. Outbound-only, never raises."""

    def __init__(self, telemetry_cfg: dict | None = None):
        self.cfg = (dict(telemetry_cfg) if telemetry_cfg is not None
                    else dict(config.TELEMETRY))

    def report(self, payload: dict) -> bool:
        """POST `payload` as JSON to the endpoint. Return True only on a 2xx.

        If reporting is disabled (the default), the payload is logged at debug
        and False is returned. On ANY failure or non-2xx response the payload
        is logged with the "TELEMETRY-PAYLOAD" marker (so the schema is
        inspectable) and False is returned. Never raises.
        """
        endpoint = str(self.cfg.get("endpoint", "")).rstrip("/")
        if not self.cfg.get("enabled") or not endpoint:
            log.debug("telemetry disabled; payload not sent: %s", payload)
            return False

        timeout = self.cfg.get("timeout_sec", 3.0)
        token = str(self.cfg.get("token", "") or "")

        try:
            body = json.dumps(payload).encode("utf-8")
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            req = urllib.request.Request(
                endpoint, data=body, headers=headers, method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", None) or resp.getcode()
                if 200 <= int(status) < 300:
                    return True
                self._log_fallback(payload, f"endpoint returned HTTP {status}")
                return False
        except Exception as exc:  # urllib errors, timeouts, anything — never raise
            self._log_fallback(payload, f"endpoint unreachable: {exc!r}")
            return False

    @staticmethod
    def _log_fallback(payload: dict, reason: str) -> None:
        """Emit the inspectable TELEMETRY-PAYLOAD fallback line (print + log)."""
        line = (
            f"TELEMETRY-PAYLOAD ({reason}) -- payload logged locally:\n"
            + json.dumps(payload, indent=2)
        )
        print(line)
        log.debug(line)


def build_game_summary(
    game: GameInfo,
    profile: RecommendationProfile | None,
    sessions: list[SessionMetrics],
) -> dict:
    """Build the outbound per-game performance summary payload.

    Schema (outbound only; no inbound listener consumes a response):
      node, tool, event, game, app_id, profile_version,
      target {w,h,hz,fps} | null, latest {avg_fps,p1_low_fps,p01_low_fps,
      captured_at} | null, sessions (count of ok sessions), timestamp.
    fps values are rounded to 1 decimal.
    """
    target = None
    if profile is not None:
        target = {
            "w": profile.target_w,
            "h": profile.target_h,
            "hz": profile.target_hz,
            "fps": profile.target_fps,
        }

    ok_sessions = [s for s in (sessions or []) if getattr(s, "ok", False)]
    latest = None
    if ok_sessions:
        last = max(ok_sessions, key=lambda s: s.captured_at or "")
        latest = {
            "avg_fps": _round1(last.avg_fps),
            "p1_low_fps": _round1(last.p1_low_fps),
            "p01_low_fps": _round1(last.p01_low_fps),
            "captured_at": last.captured_at,
        }

    return {
        "node": config.NODE_NAME,
        "tool": "frameseer",
        "event": "game_perf",
        "game": game.title,
        "app_id": game.app_id,
        "profile_version": profile.version if profile else 0,
        "target": target,
        "latest": latest,
        "sessions": len(ok_sessions),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
