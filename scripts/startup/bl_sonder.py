# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sonder startup hook.

Blender imports every top-level module in ``scripts/startup`` and calls its
``register()``.  Keeping the integration here means Sonder's properties,
operators, panels and launch-file watcher come up without patching Blender's
own operator package, and a failure in Sonder cannot stop the editor from
starting.
"""

from __future__ import annotations

import traceback


def register():
    try:
        import sonder

        sonder.register()
    except Exception:
        print("[Sonder] Startup registration failed")
        traceback.print_exc()


def unregister():
    try:
        import sonder

        sonder.unregister()
    except Exception:
        traceback.print_exc()
