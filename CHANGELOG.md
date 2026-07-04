# Changelog

## v0.1.0 — 2026-07-04

Initial public release.

* Hardware inventory via CIM + registry (including the qwMemorySize workaround for AMD VRAM above WMI's 4 GB cap)
* Per-game facts from PCGamingWiki (wikitext template parser, cached in SQLite)
* Hardware-tied settings recommendations with per-setting rationales
* Frametime capture via AMD-bundled PresentMon (avg / 1% / 0.1% lows, frametime stddev)
* Learning loop: noise-floor-disciplined before/after judging and single-lever tweak proposals
* Optional outbound-only telemetry (disabled by default)
