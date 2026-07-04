"""Local hardware detection for Frameseer.

Reads REAL values from the running Windows machine via CIM (powershell) and the
registry (winreg). Never guesses: anything not reliably detectable is left at its
dataclass default and recorded honestly in HardwareProfile.notes.

Key correctness details:
  * CPU boost clock is not exposed by WMI -> reported as 0 with a note.
  * Win32_VideoController.AdapterRAM is a uint32 and caps at 4 GiB, so VRAM is
    read from the GPU's registry class key ("HardwareInformation.qwMemorySize").
  * The discrete GPU is selected by excluding integrated/virtual adapters.
"""

from __future__ import annotations

import json
import subprocess
import winreg
from datetime import datetime

from .db import get_hardware, save_hardware
from .models import HardwareProfile

# GPU registry class GUID for "Display adapters".
_DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
# Integrated / virtual / fallback adapters to skip when picking the discrete GPU.
_IGPU_PATTERNS = ("intel", "basic", "remote", "microsoft")


# ---- low-level helpers ----------------------------------------------------
def _ps_cim(command: str, timeout: float = 30.0):
    """Run a powershell command and json.loads its stdout.

    Returns the parsed object (dict or list) or None on any failure. Raises
    nothing: callers decide how to record the failure.
    """
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True, text=True, timeout=timeout,
    ).stdout.strip()
    if not out:
        return None
    return json.loads(out)


def _as_list(obj):
    """Normalize ConvertTo-Json output (single object vs array) to a list."""
    if obj is None:
        return []
    return obj if isinstance(obj, list) else [obj]


def _to_int(val, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


# ---- per-component detection ----------------------------------------------
def _detect_cpu(hw: HardwareProfile) -> None:
    try:
        data = _ps_cim(
            "Get-CimInstance Win32_Processor | "
            "Select Name,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed | "
            "ConvertTo-Json"
        )
        rows = _as_list(data)
        if not rows:
            hw.notes.append("CPU: Win32_Processor returned no data")
            return
        cpu = rows[0]
        hw.cpu_model = str(cpu.get("Name", "")).strip()
        hw.cpu_cores = _to_int(cpu.get("NumberOfCores"))
        hw.cpu_threads = _to_int(cpu.get("NumberOfLogicalProcessors"))
        hw.cpu_base_mhz = _to_int(cpu.get("MaxClockSpeed"))
    except Exception as e:
        hw.notes.append(f"CPU detection failed: {e}")
    # Boost clock is never reliable from WMI.
    hw.cpu_boost_mhz = 0
    hw.notes.append("CPU boost clock not reliably detectable via WMI")


def _detect_ram(hw: HardwareProfile) -> None:
    try:
        data = _ps_cim(
            "Get-CimInstance Win32_PhysicalMemory | Select Capacity,Speed | "
            "ConvertTo-Json"
        )
        rows = _as_list(data)
        if not rows:
            hw.notes.append("RAM: Win32_PhysicalMemory returned no data")
            return
        total_bytes = sum(_to_int(r.get("Capacity")) for r in rows)
        hw.ram_total_gb = round(total_bytes / (1024 ** 3))
        speeds = [_to_int(r.get("Speed")) for r in rows if _to_int(r.get("Speed"))]
        if speeds:
            # Most common (MT/s) value across populated modules.
            hw.ram_speed_mts = max(set(speeds), key=speeds.count)
        else:
            hw.notes.append("RAM speed not reported by Win32_PhysicalMemory")
    except Exception as e:
        hw.notes.append(f"RAM detection failed: {e}")


def _detect_display(hw: HardwareProfile, controllers: list) -> None:
    """Use the active controller (one reporting a current resolution)."""
    try:
        active = None
        for c in controllers:
            if _to_int(c.get("CurrentHorizontalResolution")):
                active = c
                break
        if active is None:
            hw.notes.append("Display: no active controller reported a resolution")
            return
        hw.display_w = _to_int(active.get("CurrentHorizontalResolution"))
        hw.display_h = _to_int(active.get("CurrentVerticalResolution"))
        hw.display_hz = _to_int(active.get("CurrentRefreshRate"))
    except Exception as e:
        hw.notes.append(f"Display detection failed: {e}")


def _vram_gb_from_registry(gpu_model: str, hw: HardwareProfile) -> float:
    """Read accurate VRAM (bytes -> GB) from the GPU's display-class subkey.

    Matches the subkey whose DriverDesc equals/contains the detected GPU model
    and reads the qword 'HardwareInformation.qwMemorySize'.
    """
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _DISPLAY_CLASS) as root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, sub) as k:
                        try:
                            desc = str(winreg.QueryValueEx(k, "DriverDesc")[0])
                        except OSError:
                            continue
                        if not (desc == gpu_model
                                or desc in gpu_model or gpu_model in desc):
                            continue
                        try:
                            size = winreg.QueryValueEx(
                                k, "HardwareInformation.qwMemorySize")[0]
                        except OSError:
                            continue
                        size = _to_int(size)
                        if size > 0:
                            return round(size / (1024 ** 3), 1)
                except OSError:
                    continue
    except Exception as e:
        hw.notes.append(f"VRAM registry read failed: {e}")
        return 0.0
    hw.notes.append("VRAM not found in registry for GPU; AdapterRAM is unreliable")
    return 0.0


def _detect_adrenalin(hw: HardwareProfile) -> str:
    """AMD Adrenalin marketing version from HKLM\\SOFTWARE\\AMD\\CN, if present."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\AMD\CN") as k:
            for name in ("ReleaseVersion", "Catalyst_Version"):
                try:
                    val = str(winreg.QueryValueEx(k, name)[0]).strip()
                    if val:
                        return val
                except OSError:
                    continue
    except OSError:
        pass
    except Exception as e:
        hw.notes.append(f"Adrenalin version read failed: {e}")
        return ""
    hw.notes.append(
        "Adrenalin marketing version not in registry; see gpu_driver")
    return ""


def _detect_gpu(hw: HardwareProfile, controllers: list) -> None:
    try:
        discrete = None
        for c in controllers:
            name = str(c.get("Name", ""))
            low = name.lower()
            if any(p in low for p in _IGPU_PATTERNS):
                continue
            discrete = c
            break
        if discrete is None:
            hw.notes.append("GPU: no discrete controller found (only iGPU/virtual)")
            return
        hw.gpu_model = str(discrete.get("Name", "")).strip()
        hw.gpu_driver = str(discrete.get("DriverVersion", "")).strip()
        hw.gpu_vram_gb = _vram_gb_from_registry(hw.gpu_model, hw)
        hw.gpu_adrenalin = _detect_adrenalin(hw)
    except Exception as e:
        hw.notes.append(f"GPU detection failed: {e}")


def _video_controllers(hw: HardwareProfile) -> list:
    try:
        data = _ps_cim(
            "Get-CimInstance Win32_VideoController | "
            "Select Name,DriverVersion,AdapterRAM,CurrentHorizontalResolution,"
            "CurrentVerticalResolution,CurrentRefreshRate | ConvertTo-Json"
        )
        return _as_list(data)
    except Exception as e:
        hw.notes.append(f"Win32_VideoController query failed: {e}")
        return []


# ---- public API -----------------------------------------------------------
def detect_hardware() -> HardwareProfile:
    """Detect the local machine's hardware profile from real system sources."""
    hw = HardwareProfile()
    _detect_cpu(hw)
    _detect_ram(hw)
    controllers = _video_controllers(hw)
    _detect_gpu(hw, controllers)
    _detect_display(hw, controllers)
    hw.detected_at = datetime.now().astimezone().isoformat(timespec="seconds")
    return hw


def load_or_detect(conn) -> HardwareProfile:
    """Return the stored hardware profile, or detect, save, and return it."""
    existing = get_hardware(conn)
    if existing is not None:
        return existing
    hw = detect_hardware()
    save_hardware(conn, hw)
    return hw
