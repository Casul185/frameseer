"""Shared data contracts for Frameseer (stable integration interface)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class HardwareProfile:
    cpu_model: str = ""
    cpu_cores: int = 0
    cpu_threads: int = 0
    cpu_base_mhz: int = 0
    cpu_boost_mhz: int = 0               # 0 if not reliably detectable
    gpu_model: str = ""
    gpu_vram_gb: float = 0.0
    gpu_driver: str = ""
    gpu_adrenalin: str = ""              # "" if not in registry
    ram_total_gb: int = 0
    ram_speed_mts: int = 0
    display_w: int = 0
    display_h: int = 0
    display_hz: int = 0
    detected_at: str = ""
    notes: list[str] = field(default_factory=list)   # honesty: undetectable items


@dataclass
class GameInfo:
    key: str = ""                        # appid as str, else slug(title)
    app_id: int = 0
    title: str = ""
    install_dir: str = ""                # game folder on disk (if resolved)
    drive: str = ""                      # e.g. "F:"
    media_type: str = ""                 # "NVMe SSD" / "SATA SSD" / "HDD" / unknown


@dataclass
class GameData:
    """Per-game facts cached from PCGamingWiki (+ optional CYRI)."""
    key: str = ""
    title: str = ""
    pcgw_page: str = ""
    min_req: dict = field(default_factory=dict)   # {os,cpu,ram,hd,gpu,vram}
    rec_req: dict = field(default_factory=dict)
    notes: str = ""
    config_locations: list[str] = field(default_factory=list)
    source: str = ""                     # "pcgamingwiki" / "+cyri" / "cache"
    cyri_status: str = ""                # honest reachability note
    fetched_at: str = ""


@dataclass
class Setting:
    name: str
    value: str
    rationale: str


@dataclass
class RecommendationProfile:
    key: str = ""
    title: str = ""
    version: int = 1
    target_w: int = 0
    target_h: int = 0
    target_hz: int = 0
    target_fps: int = 0
    settings: list[Setting] = field(default_factory=list)
    basis: str = ""                      # short note on how it was derived
    created_at: str = ""


@dataclass
class SessionMetrics:
    key: str = ""
    profile_version: int = 0
    process_name: str = ""
    avg_fps: float = 0.0
    p1_low_fps: float = 0.0              # 1% low (stutter)
    p01_low_fps: float = 0.0            # 0.1% low
    frametime_ms_mean: float = 0.0
    frametime_ms_stddev: float = 0.0    # consistency
    frames: int = 0
    duration_s: float = 0.0
    scene_note: str = ""                # confound: which area/scene
    ok: bool = False
    error: str = ""
    captured_at: str = ""


@dataclass
class Tweak:
    key: str = ""
    setting: str = ""
    from_val: str = ""
    to_val: str = ""
    rationale: str = ""
    status: str = "pending"             # pending/applied/helped/no_help/reverted
    result_delta: str = ""              # measured effect once known
    created_at: str = ""
    resolved_at: str = ""
