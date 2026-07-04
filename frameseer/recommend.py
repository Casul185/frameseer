"""Frameseer: produce a starting per-setting recommendation profile tuned to a machine.

Pure stdlib. The single public entry point is ``recommend``. It reasons about the
real hardware in ``HardwareProfile`` (it branches on the fields, it does not
hardcode for one box) and emits a v0 ``RecommendationProfile`` whose every
``Setting`` carries a one-line, operator-actionable rationale. The ``learn``
module handles refinement from measured sessions; this module only seeds.
"""

from __future__ import annotations

from datetime import datetime

from .models import (
    GameData,
    GameInfo,
    HardwareProfile,
    RecommendationProfile,
    Setting,
)


# Heuristic thresholds (kept as named constants so the reasoning is legible).
_OLD_CPU_BASE_MHZ = 3800          # below this on a small thread count -> CPU-bound risk
_SMALL_THREAD_COUNT = 8           # <= this many threads is a modern-game liability
_VRAM_PRESSURE_GB = 8.0           # at/under this, ultra textures at high res is a ceiling
_VRAM_COMFORT_GB = 12.0           # at/over this, textures stop being the limiter


def _is_amd_gpu(model: str) -> bool:
    m = model.lower()
    return "amd" in m or "radeon" in m or m.strip().startswith("rx")


def _is_nvidia_gpu(model: str) -> bool:
    m = model.lower()
    return "nvidia" in m or "geforce" in m or "rtx" in m or "gtx" in m


def _gpu_has_usable_rt(model: str) -> bool:
    """Very rough: only newer NVIDIA RTX / high-end AMD do RT without collapsing.

    A 6600 XT-class card technically supports RT but pays too much for it, so we
    treat it as 'no usable RT'. We only flag RT as worth trying on clearly
    capable parts.
    """
    m = model.lower()
    if "rtx" in m:
        # RTX 30/40/50-series upper tiers can take it; be conservative and only
        # green-light obviously strong ones.
        for tag in ("4070", "4080", "4090", "3080", "3090", "5070", "5080", "5090"):
            if tag in m:
                return True
    # High-end RDNA3 (7900-class) can attempt it; everything else: no.
    if "7900" in m:
        return True
    return False


def _req_mentions_strong_gpu(req: dict) -> str:
    """Return the gpu string from a requirements dict, lowercased, or ''."""
    if not isinstance(req, dict):
        return ""
    val = req.get("gpu") or req.get("video") or ""
    return str(val).lower()


def recommend(
    hw: HardwareProfile,
    game: GameInfo,
    data: GameData | None = None,
    prior: RecommendationProfile | None = None,
) -> RecommendationProfile:
    """Return a fresh v0 starting profile tuned to ``hw`` for ``game``.

    Never raises. If ``data`` is None we recommend from hardware alone and say so
    in the basis. ``prior`` is accepted for interface symmetry but only its target
    is consulted as a soft fallback; refinement is the learn module's job.
    """
    try:
        return _recommend(hw, game, data, prior)
    except Exception as exc:  # never raise: degrade to a minimal safe profile
        now = datetime.now().isoformat(timespec="seconds")
        return RecommendationProfile(
            key=getattr(game, "key", "") or "",
            title=getattr(game, "title", "") or "",
            version=0,
            target_w=getattr(hw, "display_w", 0) or 1920,
            target_h=getattr(hw, "display_h", 0) or 1080,
            target_hz=getattr(hw, "display_hz", 0) or 60,
            target_fps=60,
            settings=[
                Setting(
                    "Resolution",
                    f"{getattr(hw, 'display_w', 0) or 1920}x{getattr(hw, 'display_h', 0) or 1080}",
                    "Native panel resolution; safe default.",
                ),
            ],
            basis=(
                "Fallback profile: recommendation engine hit an unexpected error "
                f"({exc!r}); returned conservative native-res defaults only."
            ),
            created_at=now,
        )


def _recommend(
    hw: HardwareProfile,
    game: GameInfo,
    data: GameData | None,
    prior: RecommendationProfile | None,
) -> RecommendationProfile:
    now = datetime.now().isoformat(timespec="seconds")

    # --- Resolve target geometry from the actual panel -----------------------
    target_w = hw.display_w or 1920
    target_h = hw.display_h or 1080
    target_hz = hw.display_hz or 60
    pixels = target_w * target_h
    # "High res" for GPU-load purposes: anything meaningfully above 1080p
    # (e.g. 2560x1080 ultrawide is ~33% more pixels than 1080p, 1440p ~78%).
    high_res = pixels > (1920 * 1080) * 1.15

    # --- Bottleneck call -----------------------------------------------------
    threads = hw.cpu_threads or hw.cpu_cores or 0
    base_mhz = hw.cpu_base_mhz or 0
    cpu_limited = (
        threads > 0
        and threads <= _SMALL_THREAD_COUNT
        and base_mhz > 0
        and base_mhz < _OLD_CPU_BASE_MHZ
    )

    vram = hw.gpu_vram_gb or 0.0
    vram_pressure = 0 < vram <= _VRAM_PRESSURE_GB
    vram_comfortable = vram >= _VRAM_COMFORT_GB

    is_amd = _is_amd_gpu(hw.gpu_model)
    is_nvidia = _is_nvidia_gpu(hw.gpu_model)
    rt_capable = _gpu_has_usable_rt(hw.gpu_model)

    media = (game.media_type or "").strip()
    is_hdd = media.upper() == "HDD"
    slow_storage = is_hdd or media.upper() == "SATA SSD"

    # --- Temper expectations against PCGW requirements -----------------------
    has_data = data is not None
    rec_gpu = _req_mentions_strong_gpu(getattr(data, "rec_req", {}) or {}) if has_data else ""
    min_gpu = _req_mentions_strong_gpu(getattr(data, "min_req", {}) or {}) if has_data else ""
    # Soft signal: if the game lists no demanding GPU at all (e.g. an indie /
    # stylized title), we can be far less aggressive. We can't truly parse model
    # tiers from free text, so we only look for "above recommended" cues.
    # Default stance is "demanding modern title" unless evidence says otherwise.
    likely_light = False
    if has_data and (rec_gpu or min_gpu):
        text = rec_gpu + " " + min_gpu
        for cheap in ("intel hd", "integrated", "gtx 750", "gtx 660", "gt 1030",
                      "rx 550", "rx 460", "hd 4000", "any "):
            if cheap in text:
                likely_light = True
                break

    # --- Realistic FPS target (explicit, hw-derived) -------------------------
    # Start from the refresh rate, then cap based on the bottleneck so we don't
    # promise a number the CPU can't sustain in demanding titles.
    if cpu_limited:
        # A weak 4c/8t will not feed a modern engine at 120-180 fps; aim for a
        # stable mid-target so frametimes hold. ~half of a 180 Hz panel ≈ 90.
        demanding_cap = 90
        if likely_light:
            # A light/indie title can run far above the CPU's modern-engine cap.
            demanding_cap = min(target_hz, 144)
        target_fps = min(target_hz, demanding_cap)
    else:
        # Healthy CPU: GPU usually decides. Aim near refresh but leave a little
        # headroom under the panel max for VRR.
        cap = target_hz if target_hz <= 120 else max(120, int(target_hz * 0.8))
        target_fps = min(target_hz, cap)

    # Soft carry of prior target (interface symmetry only).
    if prior is not None and not target_fps and getattr(prior, "target_fps", 0):
        target_fps = prior.target_fps

    # --- Build settings ------------------------------------------------------
    settings: list[Setting] = []

    # Resolution
    settings.append(
        Setting(
            "Resolution",
            f"{target_w}x{target_h}",
            "Native panel resolution; scaling is done by the upscaler, not by "
            "dropping to a non-native mode (avoids blur + scaler lag).",
        )
    )

    # Upscaling
    if is_amd:
        if vram_comfortable and not high_res:
            up_val = "FSR Quality or Native"
            up_why = (
                "AMD-native FSR; GPU has room at this resolution, so Native is "
                "fine if you want max clarity, FSR Quality if you want headroom."
            )
        else:
            up_val = "FSR (Quality)"
            up_why = (
                "AMD-native upscaler; Quality mode reclaims real GPU headroom at "
                f"{target_w}x{target_h} with minimal image loss."
            )
    elif is_nvidia:
        up_val = "DLSS (Quality)"
        up_why = (
            "NVIDIA card -> DLSS Quality reclaims GPU headroom with the best "
            "image; use FSR only if the game lacks DLSS."
        )
    else:
        up_val = "FSR (Quality) if available"
        up_why = (
            "Vendor-agnostic FSR Quality is the safe headroom lever; enable if "
            "the game exposes any temporal upscaler."
        )
    settings.append(Setting("Upscaling", up_val, up_why))

    # Frame cap
    settings.append(
        Setting(
            "Frame Cap",
            f"{target_fps} fps",
            f"Cap below the {target_hz} Hz refresh to stabilize frametimes and "
            "blunt CPU spikes; pairs with VRR/FreeSync if your panel has it.",
        )
    )

    # Texture Quality
    if vram_pressure:
        tex_val = "High, not Ultra"
        tex_why = (
            f"{vram:.0f} GB VRAM is a real ceiling at {target_w}x{target_h}; "
            "Ultra textures risk exceeding the pool and causing hitching."
        )
        if is_hdd:
            tex_why += " On an HDD, keep the texture pool moderate (streaming " \
                       "stutter risk) -- an SSD would noticeably help."
        elif slow_storage:
            tex_why += " On SATA SSD streaming is okay but NVMe would be smoother."
    elif vram_comfortable:
        tex_val = "Ultra"
        tex_why = (
            f"{vram:.0f} GB VRAM comfortably holds Ultra textures at "
            f"{target_w}x{target_h}; textures are near-free visual quality."
        )
        if is_hdd:
            tex_why += " HDD note: first load/stream-in may hitch; SSD helps."
    else:
        tex_val = "High"
        tex_why = (
            f"{vram:.0f} GB VRAM supports High textures at this resolution; "
            "watch VRAM use if you push Ultra."
        )
        if is_hdd:
            tex_why += " HDD: keep texture pool moderate to limit streaming stutter."
    settings.append(Setting("Texture Quality", tex_val, tex_why))

    # Shadows
    shadow_why = (
        "Shadows are one of the top GPU costs and the first quality to lower; "
        "Medium keeps contact shadows without the Ultra cascade tax."
    )
    if cpu_limited:
        shadow_why += " Lower shadow count also eases the CPU (fewer draw calls)."
    settings.append(Setting("Shadows", "Medium", shadow_why))

    # Volumetrics / Clouds / Fog
    settings.append(
        Setting(
            "Volumetrics/Clouds/Fog",
            "Low",
            "Volumetric lighting/fog is heavy on the GPU for low visual ROI; "
            "Low recovers frames you won't see lost in motion.",
        )
    )

    # Ray Tracing
    if rt_capable:
        settings.append(
            Setting(
                "Ray Tracing",
                "Low (try, then judge)",
                f"{hw.gpu_model} can attempt RT; start Low and confirm it holds "
                f"{target_fps} fps before raising -- revert if it tanks frametimes.",
            )
        )
    else:
        settings.append(
            Setting(
                "Ray Tracing",
                "Off",
                f"{hw.gpu_model or 'this GPU'} pays too much for RT at "
                f"{target_w}x{target_h}; off keeps the frame budget for resolution "
                "and stable fps.",
            )
        )

    # View / Draw Distance + crowd/NPC density
    if cpu_limited:
        vd_val = "Medium"
        vd_why = (
            "Draw/view distance and crowd/NPC density are CPU-bound levers; on "
            f"this {threads}-thread CPU, Medium curbs draw calls and simulation "
            "load that cause 1% low dips."
        )
    else:
        vd_val = "High"
        vd_why = (
            "CPU has headroom, so draw/view distance and crowd density can stay "
            "High; drop toward Medium only if you see stutter in dense scenes."
        )
    settings.append(Setting("View/Draw Distance + Crowd Density", vd_val, vd_why))

    # Anti-aliasing
    if up_val.startswith("FSR") or up_val.startswith("DLSS"):
        aa_val = "TAA (or rely on upscaler)"
        aa_why = (
            "The temporal upscaler already does AA; use in-game TAA only if you "
            "run Native, otherwise leave AA to FSR/DLSS to save cost."
        )
    else:
        aa_val = "TAA"
        aa_why = "TAA is the cheapest good edge cleanup at this resolution."
    settings.append(Setting("Anti-aliasing", aa_val, aa_why))

    # VSync
    settings.append(
        Setting(
            "VSync",
            "Off (use VRR/FreeSync if available)",
            "VSync adds input lag and can halve fps on a miss; the frame cap "
            "plus FreeSync/VRR handles tearing without that penalty.",
        )
    )

    # --- Basis (2-3 sentences) ----------------------------------------------
    bottleneck_sentence = (
        f"Bottleneck: CPU-limited -- {hw.cpu_model or 'old few-thread CPU'} "
        f"({threads}t @ {base_mhz} MHz base) will gate a strong "
        f"{hw.gpu_model or 'GPU'} in demanding titles, so the target is "
        f"{target_fps} fps (not the panel's {target_hz} Hz) and CPU levers "
        "(draw/view distance, crowd density, shadow count) are pulled back."
        if cpu_limited
        else (
            f"Bottleneck: GPU-led -- {hw.cpu_model or 'CPU'} ({threads}t @ "
            f"{base_mhz} MHz) keeps up, so {hw.gpu_model or 'the GPU'} sets the "
            f"pace; target {target_fps} of {target_hz} Hz."
        )
    )
    gpu_sentence = (
        f"{hw.gpu_model or 'GPU'} with {vram:.0f} GB VRAM is a solid "
        f"{target_w}x{target_h} card but {vram:.0f} GB caps Ultra textures, so "
        "textures sit at High and RT stays off to protect the frame budget."
        if vram_pressure
        else (
            f"{hw.gpu_model or 'GPU'} with {vram:.0f} GB VRAM has room at "
            f"{target_w}x{target_h}."
        )
    )
    if has_data:
        if likely_light:
            req_sentence = (
                "PCGW reqs list only modest GPUs, so this box sits well above "
                "recommended -- settings stay generous and the fps target is "
                "raised for this lighter title."
            )
        else:
            req_sentence = (
                "Tempered against PCGW min/recommended specs (assumed a demanding "
                "modern title); revisit if your card sits far above recommended."
            )
    else:
        req_sentence = (
            "No PCGamingWiki data was available, so this is derived from hardware "
            "alone -- verify against the game's real requirements when possible."
        )
    if is_hdd:
        req_sentence += " Game is on an HDD: expect texture/shadow streaming " \
                        "hitches; a moderate texture pool mitigates it and an SSD would help."

    basis = " ".join([bottleneck_sentence, gpu_sentence, req_sentence]).strip()

    return RecommendationProfile(
        key=game.key or (str(game.app_id) if game.app_id else ""),
        title=game.title or "",
        version=0,
        target_w=target_w,
        target_h=target_h,
        target_hz=target_hz,
        target_fps=target_fps,
        settings=settings,
        basis=basis,
        created_at=now,
    )
