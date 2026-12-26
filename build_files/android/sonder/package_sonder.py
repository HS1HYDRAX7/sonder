#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Repackage the released Android engine APK into an installable Sonder APK.

A full native ``libblender.so`` rebuild needs the complete cross-compilation
toolchain (hours, see ``ANDROID_BUILD_GUIDE.md``), so this script takes the
released Blender-for-Android 5.3.1 base APK and produces Sonder around it:

* rewrites the runtime payload (``assets/blender_runtime.zip``) by overlaying
  only the files Sonder adds or changes -- the ``sonder`` Python package,
  ``scripts/startup/bl_sonder.py``, the branded startup scripts and keymaps,
  the official splash/logo/SVG slots -- and dropping Blender's splash template;
* updates ``assets/blender_runtime.rev`` to the new payload hash so devices
  that already unpacked the base release refresh their copy;
* compiles ``BlenderActivity.java`` + ``SonderActivity.java`` to ``classes.dex``
  with ``javac`` and D8;
* compiles and links the Sonder manifest, theme, adaptive/legacy icons and
  Android 12 splash with ``aapt2``;
* copies every native library from the base APK untouched and adds the
  cross-compiled ``libsonder_core.so`` (physics/simulation core);
* aligns with ``zipalign`` and signs with ``apksigner``.

Usage (from anywhere)::

    python3 build_files/android/sonder/package_sonder.py

Tool locations default to the Termux/SDK paths used by this checkout and can
be overridden with ``--base-apk``, ``--core-lib``, ``--android-jar``,
``--d8-jar``, ``--keystore`` and the environment variables documented in
``--help``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT_DIR = Path(__file__).resolve().parent
APK_SRC = ROOT / "build_files/android/apk/app/src/main"
MANIFEST = APK_SRC / "AndroidManifest.xml"
RES_DIR = APK_SRC / "res"
JAVA_SOURCES = (
    APK_SRC / "java/org/blender/blender/BlenderActivity.java",
    APK_SRC / "java/studio/monocross/sonder/SonderActivity.java",
)

APP_NAME = "Sonder"
VERSION_NAME = "1.0.0"
ENGINE_VERSION = "5.3.1"
PACKAGE = "studio.monocross.sonder"
MIN_SDK = 31
TARGET_SDK = 34
RUNTIME_ZIP_NAME = "blender_runtime.zip"
RUNTIME_REV_NAME = "blender_runtime.rev"
CORE_LIB_NAME = "libsonder_core.so"
CORE_LIB_ENTRY = f"lib/arm64-v8a/{CORE_LIB_NAME}"
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)

# Startup scripts patched for Sonder branding/menus (relative to the repo root
# and identical inside the runtime payload).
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

# Official Sonder image assets: repo path -> runtime payload path.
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

# Base-payload entries that must exist and be replaced.
REQUIRED_BASE_ENTRIES = (
    "datafiles/splash.png",
    "datafiles/icons_svg/blender.svg",
    "datafiles/icons_svg/blender_logo_large.svg",
)

# Blender leftovers removed from the payload (nothing references this once
# datafiles/splash.png is the Sonder splash).
DROP_FROM_RUNTIME = (
    "datafiles/splash_template.xcf",
)

# The optional official banner slot.  Sonder never ships an invented banner:
# if release/datafiles/sonder/banner.png (or --banner) is absent the slot is
# simply not present in the payload and the native splash draws no banner.
BANNER_REPO_REL = "release/datafiles/sonder/banner.png"
BANNER_RUNTIME_ENTRY = "datafiles/sonder/banner.png"

DEFAULT_BASE_APK = "/tmp/opencode/sonder-base/base.apk"
DEFAULT_CORE_LIB = "/tmp/opencode/sonder-build/android/libsonder_core.so"
DEFAULT_ANDROID_JAR = "/tmp/opencode/android-sdk/android-35/android.jar"
# Termux's aapt2 (AOSP 13) cannot parse the resource table format of the API 35
# android.jar, so resource linking uses an older platform jar when needed.
AAPT2_JAR_CANDIDATES = (
    "/tmp/opencode/android-sdk/android-33/android.jar",
    "/tmp/opencode/android-sdk/android-34/android.jar",
    "/tmp/opencode/android-sdk/android-35/android.jar",
)
DEFAULT_D8_JAR = "/tmp/opencode/sonder-build/android-15/lib/d8.jar"
DEFAULT_WORK_DIR = "/tmp/opencode/sonder-package"
DEFAULT_KEYSTORE = "/tmp/opencode/sonder-build/sonder-debug.keystore"
DEFAULT_OUTPUT = ROOT / "dist" / "Sonder-1.0.0-arm64.apk"


def log(message: str) -> None:
    print(f"[sonder-package] {message}", flush=True)


def fail(message: str) -> "NoReturn":  # type: ignore[name-defined]
    print(f"[sonder-package] ERROR: {message}", file=sys.stderr, flush=True)
    raise SystemExit(1)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(cmd: list[str], *, cwd: Path | None = None, capture: bool = False) -> subprocess.CompletedProcess:
    printable = " ".join(str(c) for c in cmd)
    log(f"$ {printable}")
    return subprocess.run(
        [str(c) for c in cmd],
        cwd=str(cwd) if cwd else None,
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.STDOUT if capture else None,
    )


def tool(name: str, env_var: str | None = None) -> str:
    if env_var and os.environ.get(env_var):
        return os.environ[env_var]
    found = shutil.which(name)
    if not found:
        fail(
            f"required tool '{name}' was not found in PATH"
            + (f" (or set {env_var})" if env_var else "")
        )
    return found


def check_elf_aarch64(path: Path) -> None:
    data = path.read_bytes()[:64]
    if len(data) < 64 or data[:4] != b"\x7fELF":
        fail(f"{path} is not an ELF file")
    if data[4] != 2 or data[5] != 1:
        fail(f"{path} is not a 64-bit little-endian ELF")
    e_type, e_machine = struct.unpack_from("<HH", data, 16)
    if e_type != 3:
        fail(f"{path} is not a shared object (e_type={e_type})")
    if e_machine != 183:
        fail(f"{path} is not AArch64 (e_machine={e_machine}, expected 183)")


def default_core_lib() -> str:
    for candidate in (
        os.environ.get("SONDER_CORE_LIB_ANDROID", ""),
        DEFAULT_CORE_LIB,
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return DEFAULT_CORE_LIB


def default_android_jar() -> str:
    if os.environ.get("ANDROID_JAR"):
        return os.environ["ANDROID_JAR"]
    for base in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")):
        if base:
            candidate = Path(base) / "platforms/android-35/android.jar"
            if candidate.is_file():
                return str(candidate)
    return DEFAULT_ANDROID_JAR


def resolve_aapt2_jar(aapt2: str, android_jar: Path, explicit: str | None) -> Path:
    """Pick a framework jar the installed aapt2 can actually parse.

    javac always compiles against ``--android-jar``; aapt2 only needs attribute
    and style IDs, and old aapt2 builds (Termux ships AOSP 13) fail on the API
    35 resource table with "illegal map type 'string' (22)".  Try the explicit
    override, then platform 33/34 jars, then the main javac jar.
    """
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser().resolve())
    env_jar = os.environ.get("SONDER_AAPT2_JAR")
    if env_jar:
        candidates.append(Path(env_jar).expanduser().resolve())
    for candidate in AAPT2_JAR_CANDIDATES:
        p = Path(candidate)
        if p not in candidates:
            candidates.append(p)
    if android_jar not in candidates:
        candidates.append(android_jar)

    failures = []
    for candidate in candidates:
        if not candidate.is_file():
            failures.append(f"{candidate}: missing")
            continue
        proc = subprocess.run(
            [aapt2, "dump", "badging", str(candidate)],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        if proc.returncode == 0 and "package: name='android'" in proc.stdout:
            return candidate
        first = (proc.stdout or "unreadable").strip().splitlines()[0][:120]
        failures.append(f"{candidate}: {first}")
    fail(
        "no android.jar is readable by aapt2; pass --aapt2-jar pointing at an "
        "API 33/34 platform jar (tried: " + "; ".join(failures) + ")"
    )


# ---------------------------------------------------------------------------
# Runtime payload overlay
# ---------------------------------------------------------------------------


def collect_runtime_overlay(
    root: Path, banner: Path | None = None
) -> tuple[dict[str, Path], list[str]]:
    """Return ``{payload_arcname: repo_source_path}`` plus notes for the build."""
    overlay: dict[str, Path] = {}
    notes: list[str] = []

    pkg = root / "scripts/modules/sonder"
    if not pkg.is_dir():
        fail(f"Sonder Python package missing: {pkg}")
    for path in sorted(pkg.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(pkg)
        if "__pycache__" in rel.parts or path.suffix in (".pyc", ".pyo"):
            continue
        overlay[f"scripts/modules/sonder/{rel.as_posix()}"] = path

    for rel in PATCHED_SCRIPTS:
        src = root / rel
        if not src.is_file():
            fail(f"patched runtime script missing: {src}")
        overlay[rel] = src

    for src_rel, arcname in ASSET_OVERLAY:
        src = root / src_rel
        if not src.is_file():
            fail(f"Sonder asset missing: {src}")
        overlay[arcname] = src

    if banner is not None:
        if not banner.is_file():
            fail(f"--banner file does not exist: {banner}")
        overlay[BANNER_RUNTIME_ENTRY] = banner
        notes.append(f"official banner slot bundled from {banner}")
    else:
        repo_banner = root / BANNER_REPO_REL
        if repo_banner.is_file():
            overlay[BANNER_RUNTIME_ENTRY] = repo_banner
            notes.append(f"official banner slot bundled from {repo_banner}")
        else:
            notes.append("official banner slot empty (no banner.png delivered yet)")
    return overlay, notes


def write_entry(
    dst: zipfile.ZipFile,
    arcname: str,
    source: bytes | Path,
    *,
    compress_type: int,
    date_time: tuple[int, int, int, int, int, int] = FIXED_ZIP_TIME,
    external_attr: int = 0o644 << 16,
) -> None:
    info = zipfile.ZipInfo(arcname, date_time=date_time)
    info.compress_type = compress_type
    info.external_attr = external_attr
    info.create_system = 3
    if isinstance(source, (bytes, bytearray)):
        dst.writestr(info, bytes(source))
    else:
        info.file_size = source.stat().st_size
        with open(source, "rb") as fsrc, dst.open(info, "w", force_zip64=False) as fdst:
            shutil.copyfileobj(fsrc, fdst, 1 << 20)


def build_runtime_zip(
    base_apk: Path, out_zip: Path, overlay: dict[str, Path], drop: set[str]
) -> dict:
    """Overlay Sonder files onto the base runtime payload and write a new zip."""
    with zipfile.ZipFile(base_apk) as apk:
        try:
            runtime_bytes = apk.read(f"assets/{RUNTIME_ZIP_NAME}")
        except KeyError:
            fail(f"base APK has no assets/{RUNTIME_ZIP_NAME}")
    base_runtime_tmp = out_zip.parent / "base_runtime.zip"
    base_runtime_tmp.write_bytes(runtime_bytes)
    del runtime_bytes

    replaced: list[str] = []
    added: list[str] = []
    dropped: list[str] = []
    copied = 0
    pending = dict(overlay)

    try:
        with zipfile.ZipFile(base_runtime_tmp) as src, zipfile.ZipFile(
            out_zip, "w", allowZip64=False
        ) as dst:
            infos = src.infolist()
            names = {info.filename for info in infos}
            for required in REQUIRED_BASE_ENTRIES:
                if required not in names:
                    fail(
                        f"base runtime payload has no '{required}'; "
                        "is this the expected Blender-for-Android 5.3.1 APK?"
                    )
            for info in infos:
                name = info.filename
                if name in drop:
                    dropped.append(name)
                    continue
                if name in overlay:
                    source = overlay[name]
                    data = source.read_bytes()
                    is_png = name.lower().endswith(".png")
                    write_entry(
                        dst,
                        name,
                        data,
                        compress_type=zipfile.ZIP_STORED if is_png and len(data) > 0 else zipfile.ZIP_DEFLATED,
                    )
                    replaced.append(name)
                    pending.pop(name, None)
                    continue
                zinfo = zipfile.ZipInfo(name, date_time=info.date_time)
                zinfo.compress_type = info.compress_type
                zinfo.external_attr = info.external_attr
                zinfo.internal_attr = info.internal_attr
                zinfo.create_system = info.create_system
                zinfo.comment = info.comment
                if info.is_dir():
                    dst.writestr(zinfo, b"")
                else:
                    with src.open(info) as fsrc, dst.open(zinfo, "w", force_zip64=False) as fdst:
                        shutil.copyfileobj(fsrc, fdst, 1 << 20)
                copied += 1
            for name in sorted(pending):
                source = overlay[name]
                is_png = name.lower().endswith(".png")
                write_entry(
                    dst,
                    name,
                    source,
                    compress_type=zipfile.ZIP_STORED if is_png else zipfile.ZIP_DEFLATED,
                )
                added.append(name)
    finally:
        base_runtime_tmp.unlink(missing_ok=True)

    return {
        "copied_from_base": copied,
        "replaced": sorted(replaced),
        "added": sorted(added),
        "dropped": sorted(dropped),
        "overlay_total": len(overlay),
        "entries": replaced.__len__() + added.__len__() + copied + len(dropped),
    }


# ---------------------------------------------------------------------------
# APK assembly
# ---------------------------------------------------------------------------


def compile_java(android_jar: Path, work: Path, d8_jar: Path) -> Path:
    javac = tool("javac", "JAVAC")
    java = tool("java", "JAVA")
    classes_dir = work / "classes"
    dex_dir = work / "dex"
    classes_dir.mkdir(parents=True, exist_ok=True)
    dex_dir.mkdir(parents=True, exist_ok=True)
    for source in JAVA_SOURCES:
        if not source.is_file():
            fail(f"Java source missing: {source}")
    run(
        [
            javac,
            "-encoding",
            "UTF-8",
            "-source",
            "17",
            "-target",
            "17",
            "-Xlint:-options",
            "-classpath",
            str(android_jar),
            "-d",
            str(classes_dir),
            *[str(s) for s in JAVA_SOURCES],
        ]
    )
    class_files = sorted(classes_dir.rglob("*.class"))
    if not class_files:
        fail("javac produced no class files")
    for expected in (
        classes_dir / "org/blender/blender/BlenderActivity.class",
        classes_dir / "studio/monocross/sonder/SonderActivity.class",
    ):
        if not expected.is_file():
            fail(f"expected compiled class missing: {expected}")
    if not d8_jar.is_file():
        fail(f"D8 jar not found: {d8_jar} (pass --d8-jar)")
    run(
        [
            java,
            "-Xmx2g",
            "-cp",
            str(d8_jar),
            "com.android.tools.r8.D8",
            "--min-api",
            str(MIN_SDK),
            "--lib",
            str(android_jar),
            "--output",
            str(dex_dir),
            *[str(c) for c in class_files],
        ]
    )
    dex = dex_dir / "classes.dex"
    if not dex.is_file():
        fail("D8 did not produce classes.dex")
    return dex


def compile_resources(android_jar: Path, assets_dir: Path, work: Path) -> Path:
    aapt2 = tool("aapt2", "AAPT2")
    if not MANIFEST.is_file():
        fail(f"manifest missing: {MANIFEST}")
    if not RES_DIR.is_dir():
        fail(f"resource directory missing: {RES_DIR}")
    res_zip = work / "res.zip"
    linked_apk = work / "linked.apk"
    run([aapt2, "compile", "--dir", str(RES_DIR), "-o", str(res_zip)])
    run(
        [
            aapt2,
            "link",
            "-o",
            str(linked_apk),
            "-I",
            str(android_jar),
            "--manifest",
            str(MANIFEST),
            str(res_zip),
            "-A",
            str(assets_dir),
            "-0",
            "zip",
            "-0",
            "rev",
            "--min-sdk-version",
            str(MIN_SDK),
            "--target-sdk-version",
            str(TARGET_SDK),
        ]
    )
    if not linked_apk.is_file():
        fail("aapt2 link did not produce an APK")
    return linked_apk


def assemble_unsigned_apk(base_apk: Path, linked_apk: Path, dex: Path, core_lib: Path, out: Path) -> dict:
    base_lib_entries: list[str] = []
    added_core = False
    with zipfile.ZipFile(base_apk) as base, zipfile.ZipFile(linked_apk) as linked, zipfile.ZipFile(
        out, "w", allowZip64=False
    ) as dst:
        # 1. Resources, manifest and assets produced by aapt2.
        for info in linked.infolist():
            name = info.filename
            if name.startswith("META-INF/"):
                continue
            zinfo = zipfile.ZipInfo(name, date_time=info.date_time)
            zinfo.compress_type = info.compress_type
            zinfo.external_attr = info.external_attr
            zinfo.internal_attr = info.internal_attr
            zinfo.create_system = info.create_system
            if info.is_dir():
                dst.writestr(zinfo, b"")
            else:
                with linked.open(info) as fsrc, dst.open(zinfo, "w", force_zip64=False) as fdst:
                    shutil.copyfileobj(fsrc, fdst, 1 << 20)
        # 2. classes.dex
        write_entry(dst, "classes.dex", dex, compress_type=zipfile.ZIP_DEFLATED)
        # 3. Every native library from the base APK, untouched.
        lib_infos = sorted(
            (i for i in base.infolist() if i.filename.startswith("lib/") and not i.is_dir()),
            key=lambda i: i.filename,
        )
        if not lib_infos:
            fail("base APK contains no lib/ entries")
        for info in lib_infos:
            name = info.filename
            if name == CORE_LIB_ENTRY:
                fail(f"base APK unexpectedly already has {CORE_LIB_ENTRY}")
            zinfo = zipfile.ZipInfo(name, date_time=info.date_time)
            zinfo.compress_type = info.compress_type
            zinfo.external_attr = info.external_attr
            zinfo.internal_attr = info.internal_attr
            zinfo.create_system = info.create_system
            with base.open(info) as fsrc, dst.open(zinfo, "w", force_zip64=False) as fdst:
                shutil.copyfileobj(fsrc, fdst, 1 << 20)
            base_lib_entries.append(name)
        # 4. Sonder's cross-compiled simulation/physics core.
        write_entry(dst, CORE_LIB_ENTRY, core_lib, compress_type=zipfile.ZIP_DEFLATED)
        added_core = True
    return {
        "base_libs_copied": len(base_lib_entries),
        "core_lib_added": added_core,
    }


def ensure_keystore(
    keystore: Path, ks_pass: str, key_alias: str, key_pass: str, dname: str
) -> bool:
    if keystore.is_file():
        return False
    keytool = tool("keytool", "KEYTOOL")
    keystore.parent.mkdir(parents=True, exist_ok=True)
    run(
        [
            keytool,
            "-genkeypair",
            "-keystore",
            str(keystore),
            "-storepass",
            ks_pass,
            "-keypass",
            key_pass if key_pass else ks_pass,
            "-alias",
            key_alias,
            "-keyalg",
            "RSA",
            "-keysize",
            "2048",
            "-validity",
            "10000",
            "-dname",
            dname,
        ],
        capture=True,
    )
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-apk", default=os.environ.get("SONDER_BASE_APK", DEFAULT_BASE_APK))
    parser.add_argument("--core-lib", default=default_core_lib())
    parser.add_argument("--android-jar", default=default_android_jar())
    parser.add_argument(
        "--aapt2-jar",
        default=os.environ.get("SONDER_AAPT2_JAR", ""),
        help="framework jar for aapt2 (auto: newest platform jar readable by the installed aapt2)",
    )
    parser.add_argument("--d8-jar", default=os.environ.get("SONDER_D8_JAR", DEFAULT_D8_JAR))
    parser.add_argument("--banner", default=None, help="official banner.png to bundle (optional; kept empty when absent)")
    parser.add_argument("--keystore", default=os.environ.get("SONDER_KEYSTORE", DEFAULT_KEYSTORE))
    parser.add_argument("--ks-pass", default=os.environ.get("SONDER_KS_PASS", "android"))
    parser.add_argument("--key-alias", default=os.environ.get("SONDER_KEY_ALIAS", "androiddebugkey"))
    parser.add_argument("--key-pass", default=os.environ.get("SONDER_KEY_PASS", "android"))
    parser.add_argument("--dname", default=os.environ.get("SONDER_KEY_DNAME", "CN=Sonder Debug,O=MonoCross Studios,C=BR"))
    parser.add_argument("--output", default=os.environ.get("SONDER_APK_OUT", str(DEFAULT_OUTPUT)))
    parser.add_argument("--work-dir", default=os.environ.get("SONDER_PACKAGE_WORK", DEFAULT_WORK_DIR))
    parser.add_argument("--keep-work", action="store_true", help="keep intermediate files in --work-dir")
    parser.add_argument("--skip-verify", action="store_true", help="skip the post-build verification pass")
    args = parser.parse_args(argv)

    started = time.time()
    base_apk = Path(args.base_apk).expanduser().resolve()
    core_lib = Path(args.core_lib).expanduser().resolve()
    android_jar = Path(args.android_jar).expanduser().resolve()
    d8_jar = Path(args.d8_jar).expanduser().resolve()
    keystore = Path(args.keystore).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()
    work = Path(args.work_dir).expanduser().resolve()
    banner = Path(args.banner).expanduser().resolve() if args.banner else None

    if not base_apk.is_file():
        fail(f"base APK not found: {base_apk} (pass --base-apk)")
    if not core_lib.is_file():
        fail(f"native Sonder core not found: {core_lib} (pass --core-lib)")
    if not android_jar.is_file():
        fail(f"android.jar not found: {android_jar} (pass --android-jar)")
    check_elf_aarch64(core_lib)
    for required in ("aapt2", "zipalign", "apksigner"):
        tool(required)

    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    assets_dir = work / "assets"
    assets_dir.mkdir()

    log(f"base APK:   {base_apk} ({base_apk.stat().st_size:,} bytes, sha256 {sha256_file(base_apk)[:16]}…)")
    log(f"core lib:   {core_lib} ({core_lib.stat().st_size:,} bytes, sha256 {sha256_file(core_lib)[:16]}…)")

    overlay, notes = collect_runtime_overlay(ROOT, banner)
    for note in notes:
        log(note)
    log(f"runtime overlay: {len(overlay)} files")

    runtime_zip = assets_dir / RUNTIME_ZIP_NAME
    runtime_stats = build_runtime_zip(base_apk, runtime_zip, overlay, set(DROP_FROM_RUNTIME))
    runtime_rev = sha256_file(runtime_zip)[:16]
    (assets_dir / RUNTIME_REV_NAME).write_text(runtime_rev, encoding="ascii")
    log(
        "runtime payload: "
        f"{runtime_zip.stat().st_size:,} bytes, entries={runtime_stats['entries']} "
        f"(copied {runtime_stats['copied_from_base']}, replaced {len(runtime_stats['replaced'])}, "
        f"added {len(runtime_stats['added'])}, dropped {len(runtime_stats['dropped'])})"
    )
    log(f"runtime revision: {runtime_rev}")

    dex = compile_java(android_jar, work, d8_jar)
    log(f"classes.dex: {dex.stat().st_size:,} bytes (BlenderActivity + SonderActivity)")

    aapt2_jar = resolve_aapt2_jar(tool("aapt2", "AAPT2"), android_jar, args.aapt2_jar or None)
    log(f"aapt2 framework jar: {aapt2_jar}")
    linked_apk = compile_resources(aapt2_jar, assets_dir, work)
    log(f"aapt2 linked APK: {linked_apk.stat().st_size:,} bytes")

    unsigned = work / "unsigned.apk"
    asm_stats = assemble_unsigned_apk(base_apk, linked_apk, dex, core_lib, unsigned)
    log(
        f"assembled: {unsigned.stat().st_size:,} bytes, "
        f"{asm_stats['base_libs_copied']} base native libs + {CORE_LIB_NAME}"
    )

    zipalign = tool("zipalign")
    aligned = work / "aligned.apk"
    run([zipalign, "-f", "-p", "4", str(unsigned), str(aligned)])

    created_keystore = ensure_keystore(keystore, args.ks_pass, args.key_alias, args.key_pass, args.dname)
    if created_keystore:
        log(f"created persistent signing keystore: {keystore}")

    output.parent.mkdir(parents=True, exist_ok=True)
    signed = work / "signed.apk"
    apksigner = tool("apksigner")
    run(
        [
            apksigner,
            "sign",
            "--ks",
            str(keystore),
            "--ks-pass",
            f"pass:{args.ks_pass}",
            "--ks-key-alias",
            args.key_alias,
            "--key-pass",
            f"pass:{args.key_pass or args.ks_pass}",
            # minSdk is 31, so the JAR (v1) scheme is dead weight; v2/v3
            # signing matches the released base APK and keeps META-INF clean.
            "--v1-signing-enabled",
            "false",
            "--v2-signing-enabled",
            "true",
            "--v3-signing-enabled",
            "true",
            "--out",
            str(signed),
            str(aligned),
        ]
    )
    if not signed.is_file():
        fail("apksigner did not produce an APK")
    shutil.copyfile(signed, output)
    apk_sha256 = sha256_file(output)
    log(f"signed APK: {output} ({output.stat().st_size:,} bytes)")

    build_info = {
        "app": APP_NAME,
        "version": VERSION_NAME,
        "engine": ENGINE_VERSION,
        "package": PACKAGE,
        "apk": str(output),
        "apk_size": output.stat().st_size,
        "apk_sha256": apk_sha256,
        "base_apk_sha256": sha256_file(base_apk),
        "core_lib_sha256": sha256_file(core_lib),
        "runtime_rev": runtime_rev,
        "runtime_zip_size": runtime_zip.stat().st_size,
        "runtime_overlay_files": sorted(overlay),
        "runtime_notes": notes,
        "runtime_stats": runtime_stats,
        "base_libs_copied": asm_stats["base_libs_copied"],
        "keystore": str(keystore),
        "keystore_created": created_keystore,
        "build_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_seconds": round(time.time() - started, 1),
    }
    (output.parent / (output.name + ".sha256")).write_text(
        f"{apk_sha256}  {output.name}\n", encoding="ascii"
    )
    (output.parent / (output.name + ".build.json")).write_text(
        json.dumps(build_info, indent=2) + "\n", encoding="utf-8"
    )

    if not args.skip_verify:
        verifier = SCRIPT_DIR / "verify_sonder_apk.py"
        if not verifier.is_file():
            fail(f"verifier missing: {verifier}")
        run(
            [
                sys.executable,
                str(verifier),
                "--apk",
                str(output),
                "--base-apk",
                str(base_apk),
                "--repo-root",
                str(ROOT),
            ]
        )

    if not args.keep_work:
        shutil.rmtree(work, ignore_errors=True)
    log(f"done in {time.time() - started:.1f}s -> {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
