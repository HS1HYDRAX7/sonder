# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Register/unregister all Sonder Blender classes, properties and timers."""

from __future__ import annotations

import traceback

import bpy

from . import operators, properties, startup, ui


def _register_classes(classes) -> None:
    for cls in classes:
        try:
            bpy.utils.register_class(cls)
        except Exception:
            print(f"[Sonder] Failed to register {getattr(cls, '__name__', cls)}")
            traceback.print_exc()


def _unregister_classes(classes) -> None:
    for cls in reversed(classes):
        try:
            if getattr(cls, "is_registered", False):
                bpy.utils.unregister_class(cls)
        except Exception:
            traceback.print_exc()


def register() -> None:
    properties.register_properties()
    _register_classes(operators._classes)
    _register_classes(ui.classes)
    startup.register()


def unregister() -> None:
    startup.unregister()
    _unregister_classes(ui.classes)
    _unregister_classes(operators._classes)
    properties.unregister_properties()
