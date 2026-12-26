# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sonder: project format, native physics, mobile UI and rendering tools.

This package is loaded from Blender's ``scripts/modules`` directory.  Submodules
that do not need Blender (``snd``, ``native``) stay importable from plain Python
so the format codec and the physics binding can be tested on a workstation.
"""

from __future__ import annotations

__version__ = "1.0.0"
ENGINE_VERSION = "5.3.1"
FORMAT_VERSION = 1
APP_NAME = "Sonder"
WEBSITE = "https://monocross-studios.vercel.app/"

_REGISTRATION = None


def register() -> None:
    """Register Sonder's Blender classes, properties, startup hooks and timers."""
    global _REGISTRATION
    if _REGISTRATION is not None:
        return
    from . import registration

    _REGISTRATION = registration
    registration.register()


def unregister() -> None:
    global _REGISTRATION
    if _REGISTRATION is None:
        return
    _REGISTRATION.unregister()
    _REGISTRATION = None
