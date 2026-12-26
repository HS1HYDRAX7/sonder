# AGENTS.md

Instructions for AI coding agents (Codex and friends) working on this repository.

## What this repository is

Blender 5.3 (`v5.3.0` upstream tag) ported to Android arm64: NativeActivity +
Vulkan, no gradle in the build path, cross-compiled dependencies, touch-first
input layer. Developed and verified on a Galaxy S24 Ultra (Adreno 750); the
documented secondary target is a Galaxy Tab S8 FE (Exynos/Mali). Everything this
fork adds on top of upstream is documented in `docs/ANDROID_AI_GUIDE.md` and
`docs/ANDROID_CHANGELOG.md`.

## Non-negotiable rules

1. **Preserve upstream Blender compatibility.** This tree tracks the 5.3 release;
   keep divergence minimal and confined to files the port owns. Never re-implement
   Blender functionality with placeholders, fake tools or superficial imitations.
   If a feature is technically impossible on Android, document the limitation
   honestly instead of pretending.
2. **A change is not done until it is verified.** Prefer compile-checking against
   the Android target, and when a device is attached, test there. The build
   system has silent-success traps (below) — "it built" proves nothing by itself.
3. **Document what you change.** Add a row to the matching table in
   `docs/ANDROID_AI_GUIDE.md` and a line at the top of the matching section in
   `docs/ANDROID_CHANGELOG.md`. When something is removed or taken back out, that row
   matters most.
4. **One hypothesis per change.** When behaviour surprises you, instrument rather
   than guess (see `build_files/android/DEBUGGING_ON_DEVICE.md`).

## The build and its silent traps

Everything lives in `build_files/android/`. Full guide:
`build_files/android/BUILDING.md`. Quick reference:

```bash
python3 build_files/android/build.py lite            # build + package APK
python3 build_files/android/build.py full --install --run
python3 build_files/android/build.py lite --repackage   # after scripts/datafiles/manifest edits
python3 build_files/android/build.py full --reconfigure # after DNA/version/WITH_* edits
```

Traps that end with a successful build and old code on the device:

| Trap | Symptom | Fix |
| --- | --- | --- |
| Fast path swaps `libblender.so` only | A Python/keymap/datafile/manifest edit has no effect | `--repackage` |
| Host codegen tools stale | App dies before the first log line, nothing in `logcat -b crash` (DNA/RNA disagree) | `--reconfigure` |
| Device keeps old runtime extraction | Repackaged payload has no effect | Check `[apk] runtime revision:` changed; worst case `adb shell pm clear org.blender.blender` (erases user config — ask first) |
| `BUILD_BASE` wrong | cmake complains about missing `LIBDIR` two minutes in | pass `--build-base DIR` |

Host codegen tools (makesdna/makesrna/…) must be built with the **same**
`android_features_<config>.cmake` flags as the target, or generated RNA/DNA
silently mismatch. Each config (`lite`, `full`) keeps its own host-tools, build
and stage trees.

## Code conventions

- C++20, format with the repo-root `.clang-format`; C files are C11/gnu11.
- Every file carries an SPDX header (`GPL-2.0-or-later`).
- Android-specific code is `#ifdef __ANDROID__` and, where quality scales with
  hardware, driven by the device tier instead of hardcoded constants:
  - `intern/ghost/intern/GHOST_AndroidMemoryTier.hh` — tier detection, render
    scale, UI DPI, swapchain sizing, frame pacing (system-property overrides).
  - `source/blender/draw/intern/draw_device_tier.hh` — the same tier for the
    draw/EEVEE modules (reads `BLENDER_ANDROID_PERF_TIER`, published by the
    NativeActivity glue before Blender init).
  - Driver workarounds are scoped at runtime (e.g.
    `resource_finalize_needs_cpu_fallback()`), not to all of Android.
- Android requires unversioned sonames; `build_files/android/apk/package.sh`
  rewrites them — do not skip it.

## Debugging on a device

`build_files/android/DEBUGGING_ON_DEVICE.md` is the distilled method: the crash
buffer (`adb logcat -d -b crash`), input injection instead of asking the user,
orientation as a variable, temporary `__android_log_print` instrumentation, and
the "built, installed, and nothing changed" checklist.

## CI

`.github/workflows/android-apk.yml` builds the APK on GitHub Actions:
manual trigger, `config` choice (lite/full), cached dependency prefix in two
jobs + host tools, packages and uploads a signed APK artifact. Release signing
via repository secrets (`BLENDER_ANDROID_KEYSTORE_B64`, `_KS_PASS`, `_KEY_PASS`,
`_KEY_ALIAS`) — documented at the end of `docs/ANDROID_BUILD_GUIDE.md`. First uncached
run is 4-6 h; cached runs are well under 2 h.

## Where to find work

- `build_files/android/deps/MISSING.md` — the 53 not-yet-cross-compiled upstream
  dependencies, grouped by how much Blender needs them. Picking one off the
  "small / required" list is a well-scoped task.
- `docs/ANDROID_AI_GUIDE.md` → "Known gaps" — currently OSL (needs a host toolchain
  for shader bitcode).
- `docs/ANDROID_TOUCH_UI_SCALE_STUDY.md` and `docs/ANDROID_RENDER_REGRESSION_STUDY.md`
  record how earlier problems were found and fixed; both list follow-ups that
  were deliberately left open.
