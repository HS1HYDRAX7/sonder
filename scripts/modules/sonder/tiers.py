# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Adaptive device tiers shared by rendering, physics and UI density."""

from __future__ import annotations

import os
from typing import Any

TIER_ORDER = ("LOW", "BALANCED", "HIGH", "ULTRA")

# EEVEE 5.3 shadow_pool_size is an enum of megabyte-ish pool sizes.
PROFILES: dict[str, dict[str, Any]] = {
    "LOW": {
        "label": "Low (battery saver)",
        "taa_samples": 8,
        "taa_render_samples": 16,
        "use_taa_reprojection": True,
        "use_shadows": True,
        "shadow_pool_size": "16",
        "shadow_resolution_scale": 0.5,
        "shadow_ray_count": 1,
        "shadow_step_count": 4,
        "use_raytracing": False,
        "use_fast_gi": True,
        "resolution_percentage": 75,
        "physics_substeps": 2,
        "physics_iterations": 4,
        "physics_bake_step": 2,
        "soft_vertex_limit": 512,
        "ui_scale_hint": 1.0,
    },
    "BALANCED": {
        "label": "Balanced",
        "taa_samples": 16,
        "taa_render_samples": 32,
        "use_taa_reprojection": True,
        "use_shadows": True,
        "shadow_pool_size": "64",
        "shadow_resolution_scale": 0.75,
        "shadow_ray_count": 2,
        "shadow_step_count": 6,
        "use_raytracing": True,
        "use_fast_gi": True,
        "resolution_percentage": 100,
        "physics_substeps": 4,
        "physics_iterations": 8,
        "physics_bake_step": 1,
        "soft_vertex_limit": 2000,
        "ui_scale_hint": 1.0,
    },
    "HIGH": {
        "label": "High",
        "taa_samples": 32,
        "taa_render_samples": 64,
        "use_taa_reprojection": True,
        "use_shadows": True,
        "shadow_pool_size": "256",
        "shadow_resolution_scale": 1.0,
        "shadow_ray_count": 2,
        "shadow_step_count": 8,
        "use_raytracing": True,
        "use_fast_gi": True,
        "resolution_percentage": 100,
        "physics_substeps": 6,
        "physics_iterations": 12,
        "physics_bake_step": 1,
        "soft_vertex_limit": 8000,
        "ui_scale_hint": 1.0,
    },
    "ULTRA": {
        "label": "Ultra",
        "taa_samples": 64,
        "taa_render_samples": 128,
        "use_taa_reprojection": True,
        "use_shadows": True,
        "shadow_pool_size": "512",
        "shadow_resolution_scale": 1.0,
        "shadow_ray_count": 4,
        "shadow_step_count": 12,
        "use_raytracing": True,
        "use_fast_gi": True,
        "resolution_percentage": 100,
        "physics_substeps": 8,
        "physics_iterations": 16,
        "physics_bake_step": 1,
        "soft_vertex_limit": 20000,
        "ui_scale_hint": 1.0,
    },
}


def _total_ram_bytes() -> int:
    """Total physical RAM; Android's /proc/meminfo is readable by apps."""
    try:
        with open("/proc/meminfo", "r", encoding="ascii", errors="ignore") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return int(parts[1]) * 1024
    except (OSError, ValueError):
        pass
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return 0


def detect_tier() -> str:
    """Classify the current device, honouring explicit overrides.

    Order: ``SONDER_DEVICE_TIER`` (user/testing override), the GHOST port's
    ``BLENDER_ANDROID_PERF_TIER`` (1 lite, 2 mid, 3 high), then RAM/cores.
    """
    override = os.environ.get("SONDER_DEVICE_TIER", "").strip().upper()
    if override in PROFILES:
        return override
    native = os.environ.get("BLENDER_ANDROID_PERF_TIER", "").strip()
    if native in ("1",):
        return "LOW"
    if native in ("2", "0"):
        # 0 means detection failed: use the safe middle profile.
        return "BALANCED"
    if native in ("3",):
        return "HIGH"
    ram = _total_ram_bytes()
    try:
        cores = os.cpu_count() or 1
    except Exception:
        cores = 1
    if ram and ram < 5 * 1024**3:
        return "LOW"
    if cores < 6:
        return "LOW" if cores <= 4 else "BALANCED"
    if ram and ram < 9 * 1024**3:
        return "BALANCED"
    if ram >= 14 * 1024**3 and cores >= 12:
        return "ULTRA"
    return "HIGH"


def resolve_tier(setting: str = "AUTO") -> str:
    setting = (setting or "AUTO").upper()
    if setting in PROFILES:
        return setting
    return detect_tier()


def get_profile(tier: str) -> dict[str, Any]:
    return dict(PROFILES[resolve_tier(tier)])


def device_summary() -> dict[str, Any]:
    ram = _total_ram_bytes()
    return {
        "tier": detect_tier(),
        "ram_gb": round(ram / (1024**3), 2) if ram else None,
        "cores": os.cpu_count() or 1,
        "native_tier": os.environ.get("BLENDER_ANDROID_PERF_TIER", ""),
        "override": os.environ.get("SONDER_DEVICE_TIER", ""),
    }
