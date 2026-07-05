# Changelog

## v0.1.1 — 2026-07-05

Passive update notice (opt-out, cached, zero new deps).

* On an interactive run Frameseer now makes a best-effort check for a newer GitHub release and prints **one** stderr line if the running version is behind (`>> A new version ... is available: vX.Y.Z (you have A.B.C) — <releases URL>`). No auto-update, no nagging, and it never delays or breaks the real command. Pure `urllib` (2 s timeout), fail-silent on offline/timeout/rate-limit/JSON changes.
* Hits GitHub **at most once per 24h** via a small JSON cache under `%LOCALAPPDATA%`/`$XDG_CACHE_HOME`/`~/.cache`; a fresh cache is compared without any network call.
* New opt-out: set `FRAMESEER_NO_UPDATE_CHECK=1` to disable the check entirely.
* `frameseer/update_check.py` + `tests/test_update_check.py` (stdlib regression for semver compare, fail-silent, and opt-out; never touches the network), wired into CI.

## v0.1.0 — 2026-07-04

Initial public release.

* Hardware inventory via CIM + registry (including the qwMemorySize workaround for AMD VRAM above WMI's 4 GB cap)
* Per-game facts from PCGamingWiki (wikitext template parser, cached in SQLite)
* Hardware-tied settings recommendations with per-setting rationales
* Frametime capture via AMD-bundled PresentMon (avg / 1% / 0.1% lows, frametime stddev)
* Learning loop: noise-floor-disciplined before/after judging and single-lever tweak proposals
* Optional outbound-only telemetry (disabled by default)
