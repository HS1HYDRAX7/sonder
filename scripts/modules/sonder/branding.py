# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sonder identity helpers: official logo, splash, banner slot and about info."""

from __future__ import annotations

import os

from . import APP_NAME, ENGINE_VERSION, WEBSITE, __version__
from .tiers import device_summary, resolve_tier

RUNTIME_VERSION_DIR = "5.3"


def runtime_root() -> str | None:
    files_dir = os.environ.get("SONDER_FILES_DIR")
    if not files_dir:
        return None
    return os.path.join(files_dir, "blender", RUNTIME_VERSION_DIR)


def runtime_sonder_dir() -> str | None:
    root = runtime_root()
    return os.path.join(root, "datafiles", "sonder") if root else None


def banner_slot() -> dict:
    """Return where Sonder looked for the official banner and whether it exists.

    Sonder never invents a banner and never falls back to Blender artwork: the
    slot stays empty until the official banner is delivered as ``banner.png``
    in one of the locations checked here.
    """
    candidates = []
    # The native splash hook reads this variable; report the same file here so
    # About/diagnostics agree with what the splash actually drew.
    for env_name in ("BLENDER_CUSTOM_SPLASH_BANNER", "SONDER_BANNER"):
        env_banner = os.environ.get(env_name)
        if env_banner:
            candidates.append(env_banner)
    for ext_root in ("/storage/emulated/0", "/sdcard"):
        candidates.append(os.path.join(ext_root, "Sonder", "banner.png"))
    # A user project-adjacent banner is not used automatically: only the slot.
    runtime_dir = runtime_sonder_dir()
    if runtime_dir:
        candidates.append(os.path.join(runtime_dir, "banner.png"))
    seen = set()
    ordered = []
    for path in candidates:
        if path and path not in seen:
            seen.add(path)
            ordered.append(path)
    for path in ordered:
        if os.path.isfile(path):
            return {"present": True, "path": path, "checked": ordered}
    return {"present": False, "path": "", "checked": ordered}


def logo_path() -> str:
    env_logo = os.environ.get("SONDER_LOGO")
    if env_logo and os.path.isfile(env_logo):
        return env_logo
    runtime_dir = runtime_sonder_dir()
    if runtime_dir:
        candidate = os.path.join(runtime_dir, "logo.png")
        if os.path.isfile(candidate):
            return candidate
    return ""


def splash_path() -> str:
    env_splash = os.environ.get("BLENDER_CUSTOM_SPLASH")
    if env_splash and os.path.isfile(env_splash):
        return env_splash
    runtime_dir = runtime_sonder_dir()
    if runtime_dir:
        candidate = os.path.join(runtime_dir, "splash.png")
        if os.path.isfile(candidate):
            return candidate
    return ""


def about_lines() -> list[str]:
    from .native import available, core_version, unavailable_reason

    banner = banner_slot()
    tier_info = device_summary()
    profile_tier = resolve_tier("AUTO")
    lines = [
        f"{APP_NAME} {__version__}",
        f"Engine core: Blender {ENGINE_VERSION} (compatibility layer)",
        f"Website: {WEBSITE}",
        f"Project format: .snd v1 (full .blend compatibility)",
        f"Device tier: {profile_tier} — {tier_info.get('ram_gb') or '?'} GB RAM, {tier_info.get('cores')} cores",
    ]
    if available():
        lines.append(f"Native physics core: libsonder_core {core_version()} (API 1)")
    else:
        lines.append("Native physics core: unavailable")
        reason = unavailable_reason()
        if reason:
            lines.append(f"  {reason}")
    if banner["present"]:
        lines.append(f"Official banner slot: {banner['path']}")
    else:
        lines.append("Official banner slot: empty (awaiting banner.png)")
    return lines
