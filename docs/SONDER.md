# Sonder — Advanced 3D Creation App for Android

Sonder is a distinct 3D creation app built on the Blender 5.3.1 Android port
(`v5.3.0` upstream tag), repackaged under its own branding (`studio.monocross.sonder`)
with a native `.snd` project format, an integrated C++ physics/mass/deformation
simulation core (`libsonder_core.so`), enhanced modeling/animation/rendering
tooling, a mobile-first touch UI, and an installable, verifiable APK.

Everything in this document applies to the Sonder fork layered on top of the
Blender 5.3.1 Android base. Files the fork owns are new or patched in place;
upstream Blender compatibility is preserved and divergence is confined to files
Sonder owns (see AGENTS.md rule 1).

## 1. Branding and visual identity

| Asset | Source | Where it ships |
|-------|--------|----------------|
| Official logo | `branding/sonder.png` (source; canonical copy at `release/datafiles/sonder/logo.png`) | `release/datafiles/sonder/logo.png`, `datafiles/sonder/logo.png`, mipmap/adaptive launcher icons |
| Splash image | `branding/sonder-splash.png` (source; canonical copy at `release/datafiles/splash.png`) | `release/datafiles/splash.png`, `datafiles/splash.png`, `datafiles/sonder/splash.png` |
| Banner slot | **Empty by design** — no banner.png delivered yet | External: `/sdcard/Sonder/banner.png` or bundled `datafiles/sonder/banner.png`; only used if the file exists |

- `release/datafiles/icons_svg/blender.svg` and `blender_logo_large.svg` are
  replaced with embedded-logo SVG slots referencing Sonder artwork.
- Old Blender-branded vector drawables (`ic_launcher.xml`, `ic_splash_logo.xml`)
  were removed and replaced with PNG mipmaps/adaptive icons generated from
  `sonder.png`.
- Compiled Blender strings/icons inside `libblender.so` cannot be changed
  without a full native rebuild (impossible locally); menus use `sonder.about`
  instead of `wm.splash_about`. This is documented honestly as a limitation.

The app name, metadata, package config, menus, splash, and project references
all read "Sonder". Package: `studio.monocross.sonder`. Activity:
`studio.monocross.sonder.SonderActivity extends BlenderActivity`.

**Never** recolor or modify Blender's logo to imitate Sonder. The banner slot
is kept empty until an official banner is delivered; Sonder never invents a
banner and never falls back to Blender artwork.

## 2. Architecture

```
APK (studio.monocross.sonder)
├── lib/arm64-v8a/
│   ├── libblender.so           (released 5.3.1, byte-identical to base APK)
│   ├── libpython3*.so          (200 base libs, all preserved, CRC-verified)
│   └── libsonder_core.so       (34,480 bytes, stripped, shared-bionic linked)
├── assets/
│   ├── blender_runtime.zip     (106,030,092 bytes, stored, rev 2a7ca52ecc765808)
│   └── blender_runtime.rev     (sha256(runtime zip)[:16])
├── classes.dex                 (BlenderActivity + SonderActivity)
├── res/                        (Sonder theme, icons, mipmaps)
├── AndroidManifest.xml         (package studio.monocross.sonder, .snd + .blend filters)
└── META-INF/                   (APK Signature Scheme v3, one signer cert)
```

### Python layer (`scripts/modules/sonder/`)

Loaded from Blender's `scripts/modules` via `scripts/startup/bl_sonder.py`.
Modules:

| Module | Responsibility |
|--------|----------------|
| `__init__.py` | Version (`1.0.0`), engine (`5.3.1`), register/unregister entry points |
| `branding.py` | Logo/splash/banner slot resolution, `about_lines()` |
| `native.py` | ctypes binding to `libsonder_core.so` (API v1), struct ABI, loader |
| `physics.py` | `Simulation`: builds native world from Blender data, preview + bake |
| `properties.py` | RNA properties: world, body, constraint settings |
| `render.py` | EEVEE render profiles per device tier, AgX look |
| `tiers.py` | Adaptive device tiers (LOW/BALANCED/HIGH/ULTRA) from RAM + cores |
| `snd.py` | Pure `.snd` container codec (no bpy), checksums, migration |
| `blender_io.py` | Export/import bridge between Blender datablocks and `.snd` |
| `operators.py` | New/Open/Save/SaveAs/Export, presets, bake, preview, stop, about |
| `ui.py` | Sidebar + Properties panels, constraint list, render actions |
| `startup.py` | Boot timer, warm-open request watcher, auto-tier apply |
| `registration.py` | Class/property/startup registration |

### Native core (`source/blender/sonder/`)

- `sonder_core.h` — C ABI declaration (double-precision, +Z up, wxyz quats,
  deterministic)
- `sonder_physics.cc` — rigid bodies, soft/deformable bodies, gravity, ground
  plane, collisions, friction, elasticity, density, volume, mass distribution,
  inertia, distance constraints, impulses, shape recovery, volume preservation
- `tests/sonder_physics_tests.cc` — 24,183 host checks (passed)

Built as `libsonder_core.so` with a version script exporting only `sonder_*`
symbols, linked against shared bionic (`libc++_shared.so`, `libm.so`, `libc.so`)
— never static `libc.a`/`libm.a`. Loaded from Blender Python via `ctypes`.

### Runtime overlay (29 files)

All `scripts/modules/sonder/**`, `scripts/startup/bl_sonder.py`, 5 patched
startup scripts, 2 patched keymap files, `datafiles/splash.png`,
`datafiles/sonder/{logo,splash}.png`, `datafiles/icons_svg/{blender,blender_logo_large}.svg`;
`datafiles/splash_template.xcf` dropped. `banner.png` is absent by design.

## 3. `.snd` format specification

A `.snd` file is a ZIP archive with this fixed layout:

```
mimetype                  stored first, "application/vnd.sonder.snd"
manifest.json             format id, versions, counts, per-blob checksums
project.json              scene description: geometry, topology, materials,
                          textures, animation, physics, render, metadata
blobs/<key>               packed texture/image bytes (referenced by key)
compat.blend (optional)   full-fidelity Blender scene copy for Sonder reopen
```

Key rules:

- `mimetype` is stored (uncompressed) and first, so content sniffers recognise
  Sonder projects.
- `manifest.json` carries `payload_sha256` over `project.json` and sha256+size
  for every blob; readers reject tampered or unlisted blobs.
- Blob keys are sanitised (no `..`, no absolute paths, no leading `:`).
- Format version 1; readers reject newer formats with `SndVersionError`.
- Total uncompressed size capped at 4 GiB; manifest at 4 MiB, project at 256
  MiB, compat.blend at 2 GiB.
- The pure codec (`snd.py`) has no `bpy` imports and is tested on a workstation.

Compatibility: `.blend` import/export is fully preserved — every `.snd` save
also writes a compressed `compat.blend` copy, and loading prefers the native
scene, falling back to JSON reconstruction.

## 4. Physics core

Double precision, +Z up, wxyz quaternions, deterministic.

- **Rigid bodies**: sphere and box colliders, mass from density×volume or
  explicit mass, friction, restitution (bounce), linear/angular damping,
  gravity on/off, static colliders, impulses.
- **Soft/deformable bodies**: shape matching with stiffness/damping/recovery,
  volume preservation, elasticity, vertex-limit guard for mobile RAM.
- **World**: gravity vector, ground plane at a height, sub-steps and solver
  iterations per frame, contact counting, kinetic energy, mass/volume reports.
- **Constraints**: distance constraints between two rigid bodies or a body and
  the world, with rest length, stiffness, damping.
- **Integration with Blender**: live viewport preview (keyframes optional,
  restorable pose), baking to object keyframes (rigid) and per-frame shape keys
  (soft), constant interpolation on baked keys, presets (Rigid Box, Rigid
  Sphere, Static, Soft, Bouncy, Heavy Metal, Disable).

Quality is adjustable per device tier (substeps 2–8, iterations 4–16, soft
vertex limit 512–20000).

### ctypes binding recipe (`scripts/modules/sonder/native.py`)

1. Declare `ctypes.Structure` subclasses matching `sonder_core.h` exactly
   (`SonderRigidDesc`, `SonderSoftDesc`, `SonderConstraintDesc`); tests
   cross-check sizes and offsets against a compiled C probe.
2. Set `argtypes`/`restype` for all 22 `sonder_*` functions.
3. Optional pointer arguments (`set_rigid_state`, `apply_impulse`) are passed
   as `c_void_p` with `None` meaning "leave unchanged".
4. Loader candidates: `SONDER_CORE_LIB` env, `SONDER_NATIVE_LIB_DIR`,
   sibling of `libblender.so`/`libpython3*` via `/proc/self/maps`, repo build
   paths, bare `libsonder_core.so`. API version is checked on load.

### Android native link recipe

```bash
clang++ --target=aarch64-linux-android31 \
  --sysroot=/tmp/opencode/android-ndk-r28b/toolchains/llvm/prebuilt/linux-x86_64/sysroot \
  -nostdinc++ -isystem /data/data/com.termux/files/usr/include/c++/v1 \
  -c -fPIC -fno-exceptions -fno-rtti -O2 -std=c++17 \
  source/blender/sonder/sonder_physics.cc -o sonder_physics.o

ld.lld -m aarch64linux -shared -soname libsonder_core.so \
  --version-script exports.map --no-undefined \
  -o libsonder_core.so sonder_physics.o \
  -L$SYS/usr/lib/aarch64-linux-android/31 \
  -L$SYS/usr/lib/aarch64-linux-android \
  -lc++_shared -lm -lc

llvm-strip libsonder_core.so   # -> 34,480 bytes
```

The API-31 stub directory must precede root so the linker never pulls static
`libc.a`/`libm.a`. Result: ELF64 AArch64 DYN, SONAME `libsonder_core.so`,
NEEDED `libc++_shared.so`, `libm.so`, `libc.so`, 22 exported `sonder_*`
symbols, no static libc exports.

## 5. APK packaging and verification

Pipeline: `build_files/android/sonder/package_sonder.py` overlays 29 runtime
files onto the base 5.3.1 runtime zip, drops `splash_template.xcf`, optionally
adds `banner.png`, javac compiles both Java activities, D8 produces
`classes.dex`, aapt2 compiles+links resources (using an API 33 platform jar
because Termux's aapt2 2.19 cannot parse the API 35 `android.jar` resource
table), stream-copies 200 base `.so` files plus `libsonder_core.so`,
`zipalign -f -p 4`, `apksigner` v2/v3 signing, writes `.sha256` and `.build.json`,
then invokes the independent verifier.

Verifier (`build_files/android/sonder/verify_sonder_apk.py`) checks 127 items:
zip integrity, layout, stored entries, runtime rev hash, overlay bytes vs repo,
base runtime preservation, banner policy, manifest/badging/xmltree/resources via
aapt2, dex strings, core ELF/dynsyms/NEEDED, base lib CRC preservation,
libblender hook strings, zipalign, apksigner signature.

Result: `dist/Sonder-1.0.0-arm64.apk` (251,039,086 bytes, sha256
`57ab031127b43d901a7e03144c875f75ab0f014ef71ea325f281cc7c35fc4065`), all
127 checks pass, signed v3 with one cert
(`8e277091be08209da13dbaa587975b795ed6cbb41cd1a4fa0c1c8eec97dc62f3`),
zipalign-verified, runtime rev `2a7ca52ecc765808`.

## 6. Verified vs unperformed

### Verified (host/static)

- 29 host Python unit tests (`snd.py` round-trip/rejection, `native.py` ABI)
- 24,183 C++ host physics checks
- Full APK build through `package_sonder.py`
- 127-point independent `verify_sonder_apk.py` pass
- `apksigner verify --verbose --print-certs` passes (v3, one signer)
- `zipalign -c -p 4` passes
- `aapt2 dump badging` shows `studio.monocross.sonder`, `.snd`/`.blend` filters
- All 200 base native libs byte-identical to base APK; only `libsonder_core.so`
  added
- Runtime zip stored, rev matches sha256 prefix, no `__pycache__`/`.pyc`
- All 16 Sonder Python files in runtime match repo byte-for-byte
- `sonder.physics_stop_preview` operator ID present in dex; `sonder.about`
  present; splash env strings present

### Not performed (no device/emulator, no local `blender` binary)

- On-device install, launch, or runtime/UI test
- Live `bpy` execution inside Blender 5.3.1 on Android
- Touch controls, contextual toolbars, responsive panels on a device
- GPU/Vulkan/PBR/lighting/shadows/reflections/post-processing on Android
- CPU/GPU/RAM/loading/battery optimisation measurements on hardware
- Crash investigation and fixes on a device

The final report distinguishes host/static verification from unperformed device
testing, per AGENTS.md rule 2 ("a change is not done until it is verified" —
verification here is host/static because no device is available).

## 7. Known gaps and limitations

- Full `libblender.so` rebuild is impossible locally; the APK ships the
  released 5.3.1 native core. Sonder C++ changes reach the device only through
  `libsonder_core.so` and the Python/runtime overlay; any upstream C++ change
  needs GitHub Actions.
- No device/emulator attached; no on-device validation exists.
- Compiled C++ splash shows a version label over the custom image; `wm.splash_about`
  still carries the compiled Blender logo; menus use `sonder.about` instead.
- `wm.sysinfo`/engine internals still contain compiled Blender strings/icons
  inside `libblender.so`.
- The official banner slot is empty: no `banner.png` has been delivered.
- `sonder-about` dialog and panels document "Sonder uses the Blender 5.3.1
  engine under the hood for compatibility."

## 8. Build commands

```bash
# Host tests
SONDER_CORE_LIB=/tmp/opencode/sonder-build/host/libsonder_core.so \
  PYTHONPATH=scripts/modules PYTHONDONTWRITEBYTECODE=1 \
  /usr/bin/python3 -m unittest discover -s scripts/modules/sonder/tests -p 'test_*.py' -v

# C++ host tests
bash source/blender/sonder/tests/run_tests.sh

# Package + verify the APK (from the sonder checkout)
python3 build_files/android/sonder/package_sonder.py

# Independent verification
python3 build_files/android/sonder/verify_sonder_apk.py \
  --apk dist/Sonder-1.0.0-arm64.apk
```

## 9. Related documents

- `AGENTS.md` — non-negotiable rules for AI agents working on this tree
- `ANDROID_AI_GUIDE.md` — build, device driving, change tables (Sonder rows added)
- `ANDROID_CHANGELOG.md` — every change with commit hash (Sonder entries added)
- `ANDROID_BUILD_GUIDE.md` — long-form build walkthrough
- `build_files/android/sonder/package_sonder.py` — APK repackage pipeline
- `build_files/android/sonder/verify_sonder_apk.py` — independent APK verifier
- `source/blender/sonder/sonder_core.h` — native C ABI
- `source/blender/sonder/sonder_physics.cc` — native physics implementation
