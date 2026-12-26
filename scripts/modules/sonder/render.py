# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sonder rendering profiles built on EEVEE 5.3's settings."""

from __future__ import annotations

import bpy

from .tiers import get_profile, resolve_tier

_EEVEE_KEYS = (
    "taa_samples",
    "taa_render_samples",
    "use_taa_reprojection",
    "use_shadows",
    "shadow_pool_size",
    "shadow_resolution_scale",
    "shadow_ray_count",
    "shadow_step_count",
    "use_raytracing",
    "use_fast_gi",
)


def _set(obj, attr: str, value) -> bool:
    if not hasattr(obj, attr):
        return False
    try:
        setattr(obj, attr, value)
        return True
    except (TypeError, ValueError, AttributeError):
        return False


def apply_render_profile(scene, tier: str = "AUTO") -> dict:
    """Apply Sonder's render profile for ``tier`` without requiring a render engine switch.

    Only properties that exist in this Blender build are written, so the same
    profile works on the 5.3.1 Android core and desktop builds.
    """
    resolved = resolve_tier(tier)
    profile = get_profile(resolved)
    report = {"tier": resolved, "applied": [], "skipped": []}
    eevee = getattr(scene, "eevee", None)
    if eevee is not None:
        for key in _EEVEE_KEYS:
            if key not in profile:
                continue
            if _set(eevee, key, profile[key]):
                report["applied"].append(f"eevee.{key}")
            else:
                report["skipped"].append(f"eevee.{key}")
    render = scene.render
    if _set(render, "resolution_percentage", profile["resolution_percentage"]):
        report["applied"].append("render.resolution_percentage")
    else:
        report["skipped"].append("render.resolution_percentage")
    # EEVEE is Sonder's interactive engine on Android; only switch when the
    # current engine is unset or known to be EEVEE (do not override Cycles).
    if render.engine == "BLENDER_EEVEE":
        report["engine"] = "BLENDER_EEVEE"
    # AgX grade: pick the medium-high contrast look when present.
    try:
        view = scene.view_settings
        if hasattr(view, "view_transform") and view.view_transform != "AgX":
            view.view_transform = "AgX"
            report["applied"].append("view.view_transform=AgX")
        looks = [item.identifier for item in view.bl_rna.properties["look"].enum_items]
        for name in ("AgX - Medium High Contrast", "AgX - Medium High Contrast Punchy", "Medium High Contrast"):
            if name in looks:
                view.look = name
                report["applied"].append(f"view.look={name}")
                break
    except Exception:
        report["skipped"].append("view.look")
    # Keep physics defaults in sync when the user has not explicitly overridden.
    sonder_world = getattr(getattr(scene, "sonder", None), "world", None)
    if sonder_world is not None:
        sonder_world.substeps = profile["physics_substeps"]
        sonder_world.iterations = profile["physics_iterations"]
        sonder_world.applied_tier = resolved
    report["profile"] = profile
    return report


def apply_from_scene(scene) -> dict:
    settings = getattr(scene, "sonder", None)
    world = getattr(settings, "world", None) if settings else None
    setting = getattr(world, "quality_preset", "AUTO") if world else "AUTO"
    return apply_render_profile(scene, setting)


def ensure_eevee_scene(scene) -> bool:
    """Switch to EEVEE for interactive Sonder workflows; returns True on success."""
    try:
        if scene.render.engine != "BLENDER_EEVEE":
            scene.render.engine = "BLENDER_EEVEE"
        return True
    except Exception:
        return False
