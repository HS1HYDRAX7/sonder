#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 MonoCross Studios
# SPDX-License-Identifier: GPL-2.0-or-later
"""Generate every Sonder image asset from the official sonder.png / sonder-splash.png.

Needs Pillow (``pip install pillow``). Run from the repository root::

    python3 build_files/android/sonder/generate_assets.py

The official logo is never redrawn or recoloured: Android launcher icons, the
system splash icon, the in-app splash and every SVG slot embed pixels derived
from the official files.  Only padding, resampling and the adaptive-icon
background are applied here.
"""
from __future__ import annotations

import base64
import io
import shutil
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover - developer tool
    sys.exit("Pillow is required: pip install pillow")

ROOT = Path(__file__).resolve().parents[3]
APK_RES = ROOT / "build_files/android/apk/app/src/main/res"
DATAFILES = ROOT / "release/datafiles"
SONDER_DATA = DATAFILES / "sonder"
ICON_BG = (11, 16, 20, 255)  # #0B1014, sampled from the splash background


def save(im: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "PNG", optimize=True)


def make_rounded_tile(im: Image.Image, size: int, radius_ratio: float = 0.22) -> Image.Image:
    tile = im.convert("RGBA").resize((size, size), Image.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1),
                                           radius=int(size * radius_ratio), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(tile, (0, 0), mask)
    return out


def padded_logo(logo: Image.Image, canvas: int, content: int) -> Image.Image:
    out = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    tile = make_rounded_tile(logo, content)
    off = (canvas - content) // 2
    out.alpha_composite(tile, (off, off))
    return out


def main() -> None:
    logo_path = ROOT / "branding" / "sonder.png"
    splash_path = ROOT / "branding" / "sonder-splash.png"
    if not logo_path.is_file() or not splash_path.is_file():
        sys.exit("branding/sonder.png and branding/sonder-splash.png are required")

    logo = Image.open(logo_path).convert("RGBA")
    splash_src = Image.open(splash_path).convert("RGB")

    # Canonical runtime copies (extracted from the APK payload).
    SONDER_DATA.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(logo_path, SONDER_DATA / "logo.png")
    splash = splash_src.resize((1920, 1080), Image.LANCZOS)
    save(splash, SONDER_DATA / "splash.png")
    save(splash, DATAFILES / "splash.png")

    # Android launcher icons (legacy + adaptive foreground).
    old_vector = APK_RES / "drawable/ic_launcher.xml"
    old_splash = APK_RES / "drawable/ic_splash_logo.xml"
    for old in (old_vector, old_splash):
        if old.exists():
            old.unlink()
    densities = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
    for name, px in densities.items():
        # Legacy square icon: official logo with its own textured background,
        # rounded corners over the Sonder dark so launchers have no white plate.
        tile = make_rounded_tile(logo, px)
        canvas = Image.new("RGBA", (px, px), ICON_BG)
        canvas.alpha_composite(tile)
        save(canvas, APK_RES / f"mipmap-{name}/ic_launcher.png")
        save(canvas, APK_RES / f"mipmap-{name}/ic_launcher_round.png")
        # Adaptive foreground: 108dp canvas, mark in the central safe zone.
        fg_px = int(round(px * 108 / 48))
        save(padded_logo(logo, fg_px, int(fg_px * 0.66)),
             APK_RES / f"mipmap-{name}/ic_launcher_foreground.png")
    adaptive = """<?xml version="1.0" encoding="utf-8"?>
<!-- SPDX-FileCopyrightText: 2026 MonoCross Studios
     SPDX-License-Identifier: GPL-2.0-or-later -->
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@color/sonder_icon_background" />
    <foreground android:drawable="@mipmap/ic_launcher_foreground" />
</adaptive-icon>
"""
    for fname in ("ic_launcher.xml", "ic_launcher_round.xml"):
        p = APK_RES / "mipmap-anydpi-v26" / fname
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(adaptive)
    # Android 12+ system splash icon, padded so the mask never clips the mark.
    save(padded_logo(logo, 432, 300), APK_RES / "drawable/ic_splash_logo.png")

    # Vector slots embed the official raster; nothing is traced or recoloured.
    buf = io.BytesIO()
    logo.resize((256, 256), Image.LANCZOS).save(buf, "PNG", optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    svg = f"""<?xml version="1.0" encoding="UTF-8"?>
<!-- Sonder official logo (sonder.png), embedded losslessly for vector slots.
     SPDX-FileCopyrightText: 2026 MonoCross Studios
     SPDX-License-Identifier: GPL-2.0-or-later -->
<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">
  <image width="512" height="512" href="data:image/png;base64,{b64}"/>
</svg>
"""
    for rel in ("release/datafiles/icons_svg/blender.svg",
                "release/datafiles/icons_svg/blender_logo_large.svg",
                "release/freedesktop/icons/scalable/apps/blender.svg",
                "doc/python_api/static/blender_logo.svg"):
        p = ROOT / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(svg)
    save(logo.resize((256, 256), Image.LANCZOS), ROOT / "doc/python_api/static/favicon.png")

    # Symbolic (monochrome) mark for freedesktop; a new Sonder mark, not a Blender shape.
    symbolic = """<?xml version="1.0" encoding="UTF-8"?>
<!-- SPDX-FileCopyrightText: 2026 MonoCross Studios
     SPDX-License-Identifier: GPL-2.0-or-later -->
<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round">
  <path d="M11.6 3.2A5.4 5.4 0 1 0 13 9.4"/>
  <circle cx="8" cy="8" r="2.2"/>
  <path d="M10.6 11.6A3.4 3.4 0 0 1 5.4 10"/>
</svg>
"""
    (ROOT / "release/freedesktop/icons/symbolic/apps/blender-symbolic.svg").write_text(symbolic)

    # Windows icons (.ico) from the official logo.
    ico = logo.resize((256, 256), Image.LANCZOS)
    for rel in ("release/windows/icons/winblender.ico", "release/windows/icons/winblenderfile.ico"):
        p = ROOT / rel
        if p.parent.is_dir():
            ico.save(p, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("sonder assets generated")


if __name__ == "__main__":
    main()
