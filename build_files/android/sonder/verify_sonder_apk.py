#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent verification of a Sonder APK produced by package_sonder.py.

Checks the things a build log cannot prove: archive integrity, manifest and
resource values, dex contents, runtime payload overlay and hashes, native
library ELF metadata and dependency closure, base-library preservation,
zipalign and apksigner verification.

Usage::

    python3 build_files/android/sonder/verify_sonder_apk.py \
        --apk dist/Sonder-1.0.0-arm64.apk \
        --base-apk /tmp/opencode/sonder-base/base.apk

Exit code is 0 only when every check passes.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT_DEFAULT = Path(__file__).resolve().parents[3]

PACKAGE = "studio.monocross.sonder"
VERSION_CODE = "5301001"
VERSION_NAME = "1.0.0 (Engine 5.3.1)"
LAUNCH_ACTIVITY = "studio.monocross.sonder.SonderActivity"
MIN_SDK = "31"
TARGET_SDK = "34"
RUNTIME_ZIP_NAME = "blender_runtime.zip"
RUNTIME_REV_NAME = "blender_runtime.rev"
CORE_LIB_ENTRY = "lib/arm64-v8a/libsonder_core.so"
BASELINE_LIBS = 200  # native libraries in the released 5.3.1 base APK

PATCHED_SCRIPTS = (
    "scripts/startup/bl_sonder.py",
    "scripts/startup/bl_ui/space_topbar.py",
    "scripts/startup/bl_ui/space_userpref.py",
    "scripts/startup/bl_ui/space_filebrowser.py",
    "scripts/startup/bl_operators/wm.py",
    "scripts/startup/bl_operators/userpref.py",
    "scripts/presets/keyconfig/keymap_data/blender_default.py",
    "scripts/presets/keyconfig/keymap_data/industry_compatible_data.py",
)
ASSET_OVERLAY = (
    ("release/datafiles/splash.png", "datafiles/splash.png"),
    ("release/datafiles/sonder/logo.png", "datafiles/sonder/logo.png"),
    ("release/datafiles/sonder/splash.png", "datafiles/sonder/splash.png"),
    ("release/datafiles/icons_svg/blender.svg", "datafiles/icons_svg/blender.svg"),
    (
        "release/datafiles/icons_svg/blender_logo_large.svg",
        "datafiles/icons_svg/blender_logo_large.svg",
    ),
)
DROPPED_FROM_RUNTIME = ("datafiles/splash_template.xcf",)
BANNER_REPO_REL = "release/datafiles/sonder/banner.png"
BANNER_RUNTIME_ENTRY = "datafiles/sonder/banner.png"

EXPECTED_CORE_EXPORTS = frozenset(
    {
        "sonder_core_api_version",
        "sonder_core_version_string",
        "sonder_world_add_constraint",
        "sonder_world_add_rigid",
        "sonder_world_add_soft",
        "sonder_world_apply_impulse",
        "sonder_world_body_count",
        "sonder_world_contact_count",
        "sonder_world_create",
        "sonder_world_destroy",
        "sonder_world_get_rigid_mass",
        "sonder_world_get_rigid_state",
        "sonder_world_get_soft_mass",
        "sonder_world_get_soft_positions",
        "sonder_world_get_soft_velocities",
        "sonder_world_get_soft_vertex_count",
        "sonder_world_kinetic_energy",
        "sonder_world_set_gravity",
        "sonder_world_set_ground",
        "sonder_world_set_quality",
        "sonder_world_set_rigid_state",
        "sonder_world_step",
    }
)
PLATFORM_LIBS = {
    "libc.so",
    "libm.so",
    "libdl.so",
    "liblog.so",
    "libandroid.so",
    "libz.so",
    "libEGL.so",
    "libGLESv2.so",
    "libGLESv3.so",
    "libvulkan.so",
    "libOpenSLES.so",
}
RUNTIME_ALLOWED_NEEDED = {"libc++_shared.so"} | PLATFORM_LIBS


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Verifier:
    def __init__(self, apk: Path, base_apk: Path | None, repo: Path, expect_banner: bool = False):
        self.apk = apk
        self.base_apk = base_apk
        self.repo = repo
        self.expect_banner = expect_banner
        self.passed = 0
        self.failed: list[str] = []
        self.notes: list[str] = []
        self.tmp = Path(tempfile.mkdtemp(prefix="sonder-verify-"))

    # -- harness ----------------------------------------------------------
    def check(self, condition: bool, label: str, detail: str = "") -> bool:
        if condition:
            self.passed += 1
            print(f"  PASS  {label}" + (f" [{detail}]" if detail else ""))
        else:
            self.failed.append(label + (f": {detail}" if detail else ""))
            print(f"  FAIL  {label}" + (f" [{detail}]" if detail else ""))
        return bool(condition)

    def section(self, title: str) -> None:
        print(f"\n== {title} ==")

    def cleanup(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers ----------------------------------------------------------
    @staticmethod
    def _run(cmd: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run([str(c) for c in cmd], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    @staticmethod
    def _tool(name: str) -> str | None:
        return shutil.which(name)

    # -- checks -----------------------------------------------------------
    def verify_container(self, zf: zipfile.ZipFile) -> None:
        self.section("APK container")
        self.check(zf.testzip() is None, "APK zip CRC integrity")
        names = zf.namelist()
        self.check(len(names) == len(set(names)), "no duplicate APK entries", f"{len(names)} entries")
        self.check(not any(n.startswith("META-INF/") for n in names), "no stale META-INF signature entries")
        bad = [
            n
            for n in names
            if n.startswith("/") or "\\" in n or ".." in n.split("/") or n.startswith("./")
        ]
        self.check(not bad, "entry names are safe relative paths", ", ".join(bad[:3]))
        size = self.apk.stat().st_size
        self.check(size > 200_000_000, "APK size includes the engine payload", f"{size:,} bytes")

    def verify_required_entries(self, zf: zipfile.ZipFile) -> list[str]:
        self.section("APK layout")
        names = set(zf.namelist())
        required = [
            "AndroidManifest.xml",
            "resources.arsc",
            "classes.dex",
            f"assets/{RUNTIME_ZIP_NAME}",
            f"assets/{RUNTIME_REV_NAME}",
            CORE_LIB_ENTRY,
            "lib/arm64-v8a/libblender.so",
            "lib/arm64-v8a/libc++_shared.so",
            "lib/arm64-v8a/libpython3_13_bin.so",
            "lib/arm64-v8a/libpython3.13.so",
            "res/drawable/ic_splash_logo.png",
        ]
        for entry in required:
            self.check(entry in names, f"has {entry}")
        for old in ("res/drawable/ic_launcher.xml", "res/drawable/ic_splash_logo.xml"):
            self.check(old not in names, f"old Blender vector drawable removed: {old}")
        for density in ("mdpi", "hdpi", "xhdpi", "xxhdpi", "xxxhdpi"):
            for stem in ("ic_launcher", "ic_launcher_round", "ic_launcher_foreground"):
                matches = [
                    n
                    for n in names
                    if n.startswith(f"res/mipmap-{density}") and n.endswith(f"/{stem}.png")
                ]
                self.check(bool(matches), f"icon mipmap {density}/{stem}.png", matches[0] if matches else "missing")
        # Stored entries the platform expects aligned/uncompressed.
        for stored in (f"assets/{RUNTIME_ZIP_NAME}", f"assets/{RUNTIME_REV_NAME}", "resources.arsc"):
            info = zf.getinfo(stored)
            self.check(info.compress_type == zipfile.ZIP_STORED, f"{stored} is stored uncompressed")
        return sorted(names)

    def verify_runtime(self, zf: zipfile.ZipFile) -> None:
        self.section("Runtime payload (assets/blender_runtime.zip)")
        runtime_bytes = zf.read(f"assets/{RUNTIME_ZIP_NAME}")
        rev_bytes = zf.read(f"assets/{RUNTIME_REV_NAME}")
        rev = rev_bytes.decode("ascii", "replace").strip()
        runtime_sha = sha256_bytes(runtime_bytes)
        self.check(bool(re.fullmatch(r"[0-9a-f]{16}", rev)), "runtime revision is 16 hex chars", rev)
        self.check(rev == runtime_sha[:16], "runtime revision equals sha256(runtime zip)[:16]", runtime_sha[:16])
        self.notes.append(f"runtime rev {rev}")

        rt = zipfile.ZipFile(io.BytesIO(runtime_bytes))
        try:
            self.check(rt.testzip() is None, "runtime zip CRC integrity")
            rt_names = rt.namelist()
            self.check(len(rt_names) == len(set(rt_names)), "no duplicate runtime entries", f"{len(rt_names)} entries")
            self.check(
                not any("__pycache__" in n.split("/") or n.endswith((".pyc", ".pyo")) for n in rt_names),
                "runtime has no __pycache__ / .pyc / .pyo",
            )
            bad = [n for n in rt_names if n.startswith("/") or "\\" in n or ".." in n.split("/")]
            self.check(not bad, "runtime entry paths are clean", ", ".join(bad[:3]))
            rt_set = set(rt_names)
            for dropped in DROPPED_FROM_RUNTIME:
                self.check(dropped not in rt_set, f"Blender leftover dropped from runtime: {dropped}")

            # Sonder Python package.
            pkg = self.repo / "scripts/modules/sonder"
            expected_pkg = {}
            for path in sorted(pkg.rglob("*")):
                if not path.is_file():
                    continue
                rel = path.relative_to(pkg)
                if "__pycache__" in rel.parts or path.suffix in (".pyc", ".pyo"):
                    continue
                expected_pkg[f"scripts/modules/sonder/{rel.as_posix()}"] = path
            mismatched = []
            for arc, src in expected_pkg.items():
                if arc not in rt_set:
                    mismatched.append(f"missing {arc}")
                elif rt.read(arc) != src.read_bytes():
                    mismatched.append(f"differs {arc}")
            self.check(
                not mismatched,
                f"all {len(expected_pkg)} Sonder Python files match the repo byte-for-byte",
                "; ".join(mismatched[:3]),
            )
            extra_pkg = [
                n
                for n in rt_names
                if n.startswith("scripts/modules/sonder/")
                and n not in expected_pkg
                and not n.endswith("/")
            ]
            self.check(not extra_pkg, "no unexpected files under scripts/modules/sonder", ", ".join(extra_pkg[:3]))

            # Patched startup scripts / keymaps.
            for rel in PATCHED_SCRIPTS:
                src = self.repo / rel
                ok = rel in rt_set and rt.read(rel) == src.read_bytes()
                self.check(ok, f"patched script matches repo: {rel}")

            # Official assets.
            for src_rel, arc in ASSET_OVERLAY:
                src = self.repo / src_rel
                ok = arc in rt_set and rt.read(arc) == src.read_bytes()
                self.check(ok, f"asset matches repo: {arc} <- {src_rel}")
            for png_entry in ("datafiles/splash.png", "datafiles/sonder/logo.png", "datafiles/sonder/splash.png"):
                data = rt.read(png_entry)
                self.check(data[:8] == b"\x89PNG\r\n\x1a\n", f"{png_entry} is a PNG")
            svg = rt.read("datafiles/icons_svg/blender.svg").decode("utf-8", "replace")
            self.check(
                "data:image/png;base64," in svg and "blender.org" not in svg.lower(),
                "SVG logo slot embeds the official Sonder raster (no Blender artwork)",
            )

            # Banner slot policy.
            repo_banner = self.repo / BANNER_REPO_REL
            if self.expect_banner or repo_banner.is_file():
                self.check(BANNER_RUNTIME_ENTRY in rt_set, "official banner bundled in slot datafiles/sonder/banner.png")
            else:
                self.check(
                    BANNER_RUNTIME_ENTRY not in rt_set,
                    "banner slot left empty (no invented banner)",
                )

            # Keymap shortcuts point at Sonder operators.
            km = rt.read("scripts/presets/keyconfig/keymap_data/blender_default.py").decode("utf-8", "replace")
            self.check('"sonder.open_project"' in km and '"sonder.save_project"' in km, "default keymap uses Sonder project operators")
            im = rt.read("scripts/presets/keyconfig/keymap_data/industry_compatible_data.py").decode("utf-8", "replace")
            self.check('"sonder.open_project"' in im and '"sonder.save_project"' in im, "industry keymap uses Sonder project operators")

            # Startup auto-discovery hook.
            hook = rt.read("scripts/startup/bl_sonder.py").decode("utf-8", "replace")
            self.check("def register()" in hook and "def unregister()" in hook, "scripts/startup/bl_sonder.py defines register/unregister")
            topbar = rt.read("scripts/startup/bl_ui/space_topbar.py").decode("utf-8", "replace")
            self.check('"sonder.about"' in topbar and 'text="Sonder"' in topbar, "top bar menu presents Sonder identity")
            self.check('"wm.splash_about"' not in topbar, "top bar no longer opens the compiled Blender about dialog")

            # Base payload preservation.
            if self.base_apk:
                with zipfile.ZipFile(self.base_apk) as base:
                    base_rt = zipfile.ZipFile(io.BytesIO(base.read(f"assets/{RUNTIME_ZIP_NAME}")))
                overlay_names = set(expected_pkg) | set(PATCHED_SCRIPTS) | {a for _, a in ASSET_OVERLAY}
                if BANNER_RUNTIME_ENTRY in rt_set:
                    overlay_names.add(BANNER_RUNTIME_ENTRY)
                changed = 0
                preserved_bad = []
                for info in base_rt.infolist():
                    n = info.filename
                    if n in overlay_names or n in DROPPED_FROM_RUNTIME:
                        changed += 1
                        continue
                    if n not in rt_set:
                        preserved_bad.append(f"missing {n}")
                        continue
                    new_info = rt.getinfo(n)
                    if new_info.CRC != info.CRC or new_info.file_size != info.file_size:
                        preserved_bad.append(f"changed {n}")
                self.check(
                    not preserved_bad,
                    f"untouched base runtime entries preserved (overlaid/dropped {changed})",
                    "; ".join(preserved_bad[:3]),
                )
                base_names = set(base_rt.namelist())
                new_only = sorted(rt_set - base_names)
                asset_arcs = {a for _, a in ASSET_OVERLAY}
                unexpected_new = [
                    n
                    for n in new_only
                    if n not in expected_pkg
                    and n not in PATCHED_SCRIPTS
                    and n not in asset_arcs
                    and n != BANNER_RUNTIME_ENTRY
                ]
                self.check(not unexpected_new, "no unexpected added runtime entries", ", ".join(unexpected_new[:5]))
                base_rt.close()
        finally:
            rt.close()

    def verify_manifest(self, names: list[str]) -> None:
        self.section("Manifest and resources")
        aapt2 = self._tool("aapt2")
        if not self.check(aapt2 is not None, "aapt2 available"):
            return
        badging_proc = self._run([aapt2, "dump", "badging", str(self.apk)])
        self.check(badging_proc.returncode == 0, "aapt2 dump badging succeeds")
        badging = badging_proc.stdout
        self.check(f"package: name='{PACKAGE}'" in badging, "package is studio.monocross.sonder")
        self.check(f"versionCode='{VERSION_CODE}'" in badging, "versionCode 5301001")
        self.check(f"versionName='{VERSION_NAME}'" in badging, "versionName 1.0.0 (Engine 5.3.1)")
        self.check(f"sdkVersion:'{MIN_SDK}'" in badging, "minSdk 31")
        self.check(f"targetSdkVersion:'{TARGET_SDK}'" in badging, "targetSdk 34")
        self.check("application-label:'Sonder'" in badging, "application label is Sonder")
        self.check("application-label:'Blender'" not in badging, "no Blender application label")
        self.check(
            f"launchable-activity: name='{LAUNCH_ACTIVITY}'" in badging,
            "launchable activity is SonderActivity",
        )
        self.check("native-code: 'arm64-v8a'" in badging or "native-code:'arm64-v8a'" in badging, "native-code arm64-v8a")
        self.check("MANAGE_EXTERNAL_STORAGE" in badging, "requests MANAGE_EXTERNAL_STORAGE for shared projects")
        # Every declared application icon must exist in the APK.
        icon_refs = re.findall(r"application-icon-\d+:'([^']+)'", badging)
        self.check(bool(icon_refs), "badging lists launcher icons", f"{len(icon_refs)} densities")
        name_set = set(names)
        missing_icons = [ref for ref in icon_refs if ref not in name_set]
        self.check(not missing_icons, "all badging icon paths exist in APK", ", ".join(missing_icons[:3]))

        tree_proc = self._run([aapt2, "dump", "xmltree", "--file", "AndroidManifest.xml", str(self.apk)])
        self.check(tree_proc.returncode == 0, "aapt2 dump xmltree succeeds")
        tree = tree_proc.stdout
        self.check('package="studio.monocross.sonder"' in tree, "manifest package attribute")
        self.check(
            f'name(0x01010003)="{LAUNCH_ACTIVITY}"' in tree
            or 'name(0x01010003)=".SonderActivity"' in tree,
            "activity declared as SonderActivity",
        )
        self.check("android.app.lib_name" in tree and '"blender"' in tree, "NativeActivity loads engine lib_name=blender")
        self.check('extractNativeLibs(0x010104ea)=true' in tree, "extractNativeLibs=true")
        self.check('largeHeap(0x0101035a)=true' in tree, "largeHeap=true")
        self.check('launchMode(0x0101001d)=2' in tree, "launchMode singleTask (2)")
        self.check('exported(0x01010010)=true' in tree, "activity exported")
        self.check('pathSuffix' in tree and '".snd"' in tree, "VIEW/EDIT filter for .snd suffix")
        self.check('pathSuffix' in tree and '".blend"' in tree, "VIEW/EDIT filter for .blend suffix")
        self.check('"application/vnd.sonder.snd"' in tree, "VIEW/EDIT filter for Sonder MIME type")

        res_proc = self._run([aapt2, "dump", "resources", str(self.apk)])
        self.check(res_proc.returncode == 0, "aapt2 dump resources succeeds")
        res_text = res_proc.stdout
        for needle in ("Theme.Sonder", "sonder_background", "sonder_accent", "ic_splash_logo", "ic_launcher"):
            self.check(needle in res_text, f"resource table contains {needle}")

    def verify_dex(self, zf: zipfile.ZipFile) -> None:
        self.section("DEX")
        dex = zf.read("classes.dex")
        self.check(dex[:4] == b"dex\n", "classes.dex has dex magic")
        self.check(len(dex) > 10_000, "classes.dex has substantial content", f"{len(dex):,} bytes")
        declared_size = struct.unpack_from("<I", dex, 32)[0]
        self.check(declared_size == len(dex), "dex header file_size matches actual size", f"{declared_size}")
        for marker in (
            b"Lorg/blender/blender/BlenderActivity;",
            b"Lstudio/monocross/sonder/SonderActivity;",
            b"publishSonderRuntimeEnv",
            b"requestSonderOpen",
            b"isSonderFile",
        ):
            self.check(marker in dex, f"dex contains {marker.decode()}")

    def verify_core_lib(self, zf: zipfile.ZipFile) -> None:
        self.section("Native Sonder core (libsonder_core.so)")
        core_path = self.tmp / "libsonder_core.so"
        core_path.write_bytes(zf.read(CORE_LIB_ENTRY))
        data = core_path.read_bytes()
        self.check(data[:4] == b"\x7fELF", "ELF magic")
        self.check(data[4] == 2 and data[5] == 1, "ELF64 little-endian")
        e_type, e_machine = struct.unpack_from("<HH", data, 16)
        self.check(e_type == 3, "ELF type DYN (shared object)", f"e_type={e_type}")
        self.check(e_machine == 183, "ELF machine AArch64", f"e_machine={e_machine}")
        readelf = self._tool("readelf")
        if not self.check(readelf is not None, "readelf available"):
            return
        dyn = self._run([readelf, "-d", str(core_path)]).stdout
        self.check("SONAME" in dyn and "[libsonder_core.so]" in dyn, "SONAME libsonder_core.so")
        needed = re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", dyn)
        self.check(bool(needed), "declares DT_NEEDED dependencies", ", ".join(needed))
        apk_libs = {n.split("/")[-1] for n in zf.namelist() if n.startswith("lib/arm64-v8a/")}
        bad_needed = [n for n in needed if n not in RUNTIME_ALLOWED_NEEDED and n not in apk_libs]
        self.check(not bad_needed, "all non-platform NEEDED libs ship in the APK", ", ".join(bad_needed))
        self.check("libc++_shared.so" in needed, "links shared libc++ (libc++_shared.so)")
        self.check("libc.so" in needed and "libm.so" in needed, "links platform libc/libm instead of static bionic")

        syms = self._run([readelf, "--dyn-syms", "-W", str(core_path)]).stdout
        exported = set()
        for line in syms.splitlines():
            parts = line.split()
            if len(parts) >= 8 and parts[6] != "UND":
                exported.add(parts[7])
        func_prefix = set()
        for line in syms.splitlines():
            parts = line.split()
            if len(parts) >= 8 and parts[6] != "UND" and parts[3] in ("FUNC", "OBJECT"):
                func_prefix.add(parts[7])
        self.check(func_prefix == EXPECTED_CORE_EXPORTS, "exports exactly the 22 sonder_* API symbols",
                   f"extra={sorted(func_prefix - EXPECTED_CORE_EXPORTS)[:4]} missing={sorted(EXPECTED_CORE_EXPORTS - func_prefix)[:4]}")
        # No static bionic leftovers: malloc/free must not be exported or defined here.
        self.check(not ({"malloc", "free", "calloc", "realloc"} & exported), "does not embed a static libc allocator")
        self.check(len(data) < 200_000, "core library is compact after strip", f"{len(data):,} bytes")

    def verify_base_libs(self, zf: zipfile.ZipFile) -> None:
        if not self.base_apk:
            return
        self.section("Native library preservation vs base APK")
        apk_infos = {i.filename: i for i in zf.infolist() if i.filename.startswith("lib/") and not i.is_dir()}
        with zipfile.ZipFile(self.base_apk) as base:
            base_infos = {i.filename: i for i in base.infolist() if i.filename.startswith("lib/") and not i.is_dir()}
        self.check(len(base_infos) == BASELINE_LIBS, f"base APK has {BASELINE_LIBS} native libraries", f"{len(base_infos)}")
        missing = sorted(set(base_infos) - set(apk_infos))
        self.check(not missing, "every base native library is present", ", ".join(missing[:3]))
        changed = [
            n
            for n, bi in base_infos.items()
            if n in apk_infos and (apk_infos[n].CRC != bi.CRC or apk_infos[n].file_size != bi.file_size)
        ]
        self.check(not changed, "every base native library is byte-identical (CRC)", ", ".join(changed[:3]))
        extra = sorted(set(apk_infos) - set(base_infos))
        self.check(extra == [CORE_LIB_ENTRY], "only libsonder_core.so was added to lib/", ", ".join(extra))

        # The base engine must still expose the native custom-splash hooks.
        markers = (b"BLENDER_CUSTOM_SPLASH\x00", b"BLENDER_CUSTOM_SPLASH_BANNER\x00")
        found = {m: False for m in markers}
        with zf.open("lib/arm64-v8a/libblender.so") as fh:
            tail = b""
            while True:
                chunk = fh.read(4 << 20)
                if not chunk:
                    break
                window = tail + chunk
                for m in markers:
                    if not found[m] and m in window:
                        found[m] = True
                tail = window[-128:]
                if all(found.values()):
                    break
        for m in markers:
            self.check(found[m], f"libblender.so contains {m[:-1].decode()} hook")

    def verify_alignment_and_signature(self) -> None:
        self.section("Alignment and signature")
        zipalign = self._tool("zipalign")
        if self.check(zipalign is not None, "zipalign available"):
            proc = self._run([zipalign, "-c", "-p", "4", str(self.apk)])
            self.check(proc.returncode == 0, "zipalign -c -p 4 passes", (proc.stdout or "").strip()[:80])
        apksigner = self._tool("apksigner")
        if self.check(apksigner is not None, "apksigner available"):
            proc = self._run([apksigner, "verify", "--verbose", "--print-certs", str(self.apk)])
            out = proc.stdout
            self.check(proc.returncode == 0 and "Verifies" in out, "apksigner verify passes")
            v2 = "Verified using v2 scheme (APK Signature Scheme v2): true" in out
            v3 = "Verified using v3 scheme (APK Signature Scheme v3): true" in out
            self.check(v2 or v3, "signed with APK Signature Scheme v2/v3", f"v2={v2} v3={v3}")
            certs = re.findall(r"Signer #\d+ certificate SHA-256 digest: ([0-9a-f]{64})", out)
            self.check(len(certs) == 1, "exactly one signer certificate", ", ".join(c[:16] + "…" for c in certs))
            if certs:
                self.notes.append(f"signer sha256 {certs[0]}")

    def run(self) -> int:
        print(f"Sonder APK verification: {self.apk}")
        if not self.check(self.apk.is_file(), "APK file exists"):
            return 1
        try:
            with zipfile.ZipFile(self.apk) as zf:
                self.verify_container(zf)
                names = self.verify_required_entries(zf)
                self.verify_runtime(zf)
                self.verify_manifest(names)
                self.verify_dex(zf)
                self.verify_core_lib(zf)
                self.verify_base_libs(zf)
            self.verify_alignment_and_signature()
        except Exception as exc:  # keep the report even on unexpected errors
            import traceback

            traceback.print_exc()
            self.failed.append(f"unexpected error: {exc!r}")
        finally:
            self.cleanup()
        print("\n== Summary ==")
        print(f"checks passed: {self.passed}")
        print(f"checks failed: {len(self.failed)}")
        for note in self.notes:
            print(f"note: {note}")
        if self.failed:
            print("\nFAILED CHECKS:")
            for item in self.failed:
                print(f"  - {item}")
            print("\nRESULT: FAIL")
            return 1
        print("\nRESULT: PASS")
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify a packaged Sonder APK")
    parser.add_argument("--apk", required=True)
    parser.add_argument("--base-apk", default=os.environ.get("SONDER_BASE_APK", ""))
    parser.add_argument("--repo-root", default=str(ROOT_DEFAULT))
    parser.add_argument("--expect-banner", action="store_true", help="require datafiles/sonder/banner.png in the runtime")
    args = parser.parse_args(argv)
    base = Path(args.base_apk).expanduser().resolve() if args.base_apk else None
    verifier = Verifier(
        Path(args.apk).expanduser().resolve(),
        base,
        Path(args.repo_root).expanduser().resolve(),
        expect_banner=args.expect_banner,
    )
    return verifier.run()


if __name__ == "__main__":
    raise SystemExit(main())
