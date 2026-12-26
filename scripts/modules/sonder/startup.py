# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Startup integration: launch-file handling, warm intents and adaptive tier defaults."""

from __future__ import annotations

import os
import time
import traceback

import bpy

from . import branding, render, tiers

_BOOT_FN = None
_WATCH_FN = None
_OPEN_REQUEST_FN = None
_PENDING_REQUEST = {"path": "", "queued_at": 0.0}
_WATCH_INTERVAL = 0.75


def _log(message: str) -> None:
    print(f"[Sonder] {message}")


def _apply_auto_tier() -> None:
    """Apply the detected device tier once for scenes left on Auto quality."""
    try:
        scene = getattr(bpy.context, "scene", None)
        if scene is None:
            return
        settings = getattr(scene, "sonder", None)
        world = getattr(settings, "world", None) if settings else None
        if world is None:
            return
        if str(world.quality_preset) != "AUTO":
            return
        detected = tiers.detect_tier()
        if str(world.applied_tier) == detected:
            return
        report = render.apply_render_profile(scene, "AUTO")
        _log(
            f"Device tier {report['tier']} applied "
            f"({len(report['applied'])} render settings, {world.substeps} physics sub-steps)"
        )
    except Exception:
        traceback.print_exc()


def _open_path_now(path: str) -> None:
    """Timer callback: open a `.snd` project on the main thread with a live window."""
    try:
        window = getattr(bpy.context, "window", None)
        window_manager = getattr(bpy.context, "window_manager", None)
        if window is None or window_manager is None:
            # UI is not ready yet: retry shortly.
            return 0.4
        if not os.path.isfile(path):
            _log(f"Launch file not found: {path}")
            return None
        _log(f"Opening Sonder project: {path}")
        result = bpy.ops.sonder.open_project(filepath=path)
        if "FINISHED" not in result:
            _log(f"Opening {path} returned {result}")
        _apply_auto_tier()
    except Exception:
        traceback.print_exc()
    return None


def _schedule_open(path: str) -> None:
    if not path:
        return
    _PENDING_REQUEST["path"] = path
    _PENDING_REQUEST["queued_at"] = time.monotonic()
    try:
        bpy.app.timers.register(_open_path_now, first_interval=0.15, persistent=True)
    except Exception:
        traceback.print_exc()


def _boot() -> None:
    """Runs shortly after startup scripts load."""
    global _BOOT_FN
    _BOOT_FN = None
    try:
        launch = os.environ.pop("SONDER_ANDROID_OPEN_FILE", "") or os.environ.pop("SONDER_OPEN_FILE", "")
        if launch and os.path.isfile(launch) and launch.lower().endswith(".snd"):
            _schedule_open(launch)
        else:
            _apply_auto_tier()
    except Exception:
        traceback.print_exc()
    return None


def _consume_file_request() -> None:
    """Timer callback: consume a warm-start file request written by BlenderActivity."""
    global _OPEN_REQUEST_FN
    _OPEN_REQUEST_FN = None
    files_dir = os.environ.get("SONDER_FILES_DIR")
    if not files_dir:
        return None
    request = os.path.join(files_dir, "sonder_open_request")
    try:
        if not os.path.isfile(request):
            return None
        with open(request, "r", encoding="utf-8") as fh:
            path = fh.read(4096).strip()
        os.unlink(request)
        if path and os.path.isfile(path) and path.lower().endswith(".snd"):
            _log(f"Warm open request: {path}")
            result = bpy.ops.sonder.open_project(filepath=path)
            if "FINISHED" not in result:
                _log(f"Warm open returned {result}")
            _apply_auto_tier()
        elif path:
            _log(f"Warm open request ignored (missing or not .snd): {path}")
    except Exception:
        traceback.print_exc()
    return None


def _watch() -> float:
    """Recurring watcher for `.snd` files opened while Sonder is already running."""
    global _OPEN_REQUEST_FN
    files_dir = os.environ.get("SONDER_FILES_DIR")
    if not files_dir:
        return _WATCH_INTERVAL
    request = os.path.join(files_dir, "sonder_open_request")
    try:
        if os.path.isfile(request) and _OPEN_REQUEST_FN is None:
            _OPEN_REQUEST_FN = _consume_file_request
            try:
                bpy.app.timers.register(_consume_file_request, first_interval=0.05, persistent=True)
            except Exception:
                _OPEN_REQUEST_FN = None
    except OSError:
        pass
    return _WATCH_INTERVAL


def register() -> None:
    global _BOOT_FN, _WATCH_FN
    _BOOT_FN = _boot
    _WATCH_FN = _watch
    try:
        bpy.app.timers.register(_boot, first_interval=0.8, persistent=True)
    except Exception:
        traceback.print_exc()
    if os.environ.get("SONDER_FILES_DIR"):
        try:
            bpy.app.timers.register(_watch, first_interval=1.2, persistent=True)
        except Exception:
            traceback.print_exc()
    _log(f"{branding.APP_NAME} startup hooks ready")


def unregister() -> None:
    global _BOOT_FN, _WATCH_FN, _OPEN_REQUEST_FN
    for fn in (_BOOT_FN, _WATCH_FN, _OPEN_REQUEST_FN, _open_path_now, _consume_file_request):
        if fn is None:
            continue
        try:
            if bpy.app.timers.is_registered(fn):
                bpy.app.timers.unregister(fn)
        except Exception:
            pass
    _BOOT_FN = None
    _WATCH_FN = None
    _OPEN_REQUEST_FN = None
    try:
        from .physics import stop_preview

        stop_preview(restore=True)
    except Exception:
        pass
