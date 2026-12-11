"""Pick and enable the best Cycles compute backend (headless and GUI).

Factory settings ship compute_device_type='NONE', so scene.cycles.device='GPU' silently renders on the CPU.
setup() fixes that once per process: OPTIX > CUDA > HIP > ONEAPI > METAL, all devices of that type on, CPU off.
VIBEBLEND_GPU=0 keeps Cycles on the CPU. In the GUI the user's choice is kept unless it is 'NONE' (or force=True).
"""
import os

import bpy

ORDER = ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL")
BACKEND = None  # cached result of setup()


def _prefs():
    addon = bpy.context.preferences.addons.get("cycles")
    return addon.preferences if addon else None


def _devices(cp, kind):
    if hasattr(cp, "get_devices_for_type"):
        devs = cp.get_devices_for_type(kind)
    else:  # older API: refresh and filter the shared list
        cp.compute_device_type = kind
        cp.refresh_devices() if hasattr(cp, "refresh_devices") else cp.get_devices()
        devs = cp.devices
    return [d for d in devs if d.type == kind]


def setup(force=False):
    """Enable the best GPU backend for Cycles. Returns 'OPTIX'|'CUDA'|'HIP'|'ONEAPI'|'METAL' or 'CPU'."""
    global BACKEND
    if BACKEND is not None and not force:
        return BACKEND
    if os.environ.get("VIBEBLEND_GPU", "1") == "0":
        BACKEND = "CPU"
        return BACKEND
    cp = _prefs()
    if cp is None:
        BACKEND = "CPU"
        return BACKEND
    current = cp.compute_device_type
    if not bpy.app.background and current != "NONE" and not force:
        BACKEND = current if any(d.use and d.type == current for d in _devices(cp, current)) else "CPU"
        return BACKEND
    try:
        available = {t[0] for t in cp.get_device_types(bpy.context)}
    except Exception:
        available = set(ORDER)
    for kind in ORDER:
        if kind not in available:
            continue
        try:
            gpus = _devices(cp, kind)
        except Exception:
            continue
        if not gpus:
            continue
        cp.compute_device_type = kind
        for d in cp.devices:
            d.use = d.type == kind
        BACKEND = kind
        return BACKEND
    BACKEND = "CPU"
    return BACKEND


def use_gpu(scene, want=True):
    """Set scene.cycles.device from setup(): 'GPU' only when a backend is really enabled. Returns the device."""
    dev = "GPU" if want and setup() != "CPU" else "CPU"
    scene.cycles.device = dev
    return dev
