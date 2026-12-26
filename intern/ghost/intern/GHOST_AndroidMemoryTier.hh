/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup GHOST
 *
 * Device memory and performance tier used to scale back GPU/CPU/RAM use on Android devices.
 *
 * The port classifies devices once at startup into a small set of tiers, and every
 * consumer (render scale, UI density, swapchain sizing, EEVEE quality defaults, ...)
 * reads its numbers from here so that they move together and stay overridable from
 * one place for testing: `setprop debug.blender.<key> <value>`.
 */

#pragma once

#ifdef __ANDROID__

#  include <cstdlib>
#  include <cstdint>
#  include <sys/system_properties.h>
#  include <unistd.h>

/** Maximum count of simultaneous touch pointers to keep state for. */
static constexpr int GHOST_ANDROID_MAX_TOUCH = 10;

/**
 * Read a system property as an int, or `fallback` when unset/empty/unparseable.
 *
 * Every knob below goes through this so the call sites stay one line each.
 */
inline int32_t GHOST_android_prop_int(const char *key, int32_t fallback)
{
  char value[PROP_VALUE_MAX] = {};
  if (__system_property_get(key, value) > 0 && value[0] != '\0') {
    char *end = nullptr;
    const long parsed = strtol(value, &end, 10);
    if (end != value && *end == '\0') {
      return int32_t(parsed);
    }
  }
  return fallback;
}

/** Total usable physical RAM in bytes, or 0 when it cannot be determined. */
inline uint64_t GHOST_android_total_ram_bytes()
{
  const long pages = sysconf(_SC_PHYS_PAGES);
  const long page_size = sysconf(_SC_PAGE_SIZE);
  if (pages <= 0 || page_size <= 0) {
    return 0;
  }
  return uint64_t(pages) * uint64_t(page_size);
}

/**
 * True when the device has too little RAM to afford full-resolution render targets and a
 * third swapchain image. Roomier devices keep the default (better latency and quality).
 *
 * Override with `setprop debug.blender.lowmem 1` (or `0`) for testing.
 */
inline bool GHOST_android_is_low_memory_device()
{
  static const bool is_low_memory = []() {
    const int forced = GHOST_android_prop_int("debug.blender.lowmem", -1);
    if (forced >= 0) {
      return forced != 0;
    }
    const uint64_t total_bytes = GHOST_android_total_ram_bytes();
    /* 4GB devices report ~3.4GB usable and cannot hold full-resolution EEVEE targets
     * alongside the rest of the system; 8GB+ devices are comfortable. */
    return total_bytes != 0 && total_bytes < (6ull * 1024ull * 1024ull * 1024ull);
  }();
  return is_low_memory;
}

/**
 * Coarse device performance tier, used to pick defaults that keep the viewport fluid
 * on weaker SoCs while letting flagships render at full quality.
 *
 *   0 = unknown / detection failed  -> treated as tier 1 (safe defaults)
 *   1 = lite   : low RAM or few cores; half-resolution viewport, reduced quality
 *   2 = mid    : desktop-class RAM and >= 6 cores; native resolution
 *   3 = full   : flagship (>= 8 cores and >= 8 GB); no quality reductions
 *
 * No SoC model table on purpose: `Build.SOC_MODEL` is a Java-side value and /proc
 * is closed to apps, so core count and RAM carry the signal instead, and either
 * side can be overridden with `debug.blender.tier`.
 */
inline int32_t GHOST_android_performance_tier()
{
  static const int32_t tier = []() -> int32_t {
    const int32_t forced = GHOST_android_prop_int("debug.blender.tier", -1);
    if (forced >= 0 && forced <= 3) {
      return forced;
    }
    const uint64_t ram = GHOST_android_total_ram_bytes();
    const long cores = sysconf(_SC_NPROCESSORS_ONLN);
    if (ram == 0 || cores <= 0) {
      return 1;
    }
    if (ram >= (8ull << 30) && cores >= 8) {
      return 3;
    }
    if (GHOST_android_is_low_memory_device() || cores < 6) {
      return 1;
    }
    return 2;
  }();
  return tier;
}

/**
 * Divisor applied to the native window size. 1 = native, 2 = half resolution.
 *
 * Tier 1 halves the viewport: a tiler with 3.4 GB of RAM is memory-bound on the
 * full 1440p target before any shading, and halving buys back both GPU memory and
 * the tile bandwidth that dominates its frame time. Tiers 2 and 3 render natively;
 * a user on a flagship who wants the extra frame rate can still ask for it.
 *
 * Override: `setprop debug.blender.renderdiv 2`.
 */
inline uint32_t GHOST_android_render_scale_divisor()
{
  static const uint32_t divisor = []() -> uint32_t {
    const int32_t v = GHOST_android_prop_int("debug.blender.renderdiv", -1);
    if (v >= 1 && v <= 4) {
      return uint32_t(v);
    }
    return GHOST_android_performance_tier() == 1 ? 2 : 1;
  }();
  return divisor;
}

/**
 * UI density used by Blender's desktop-oriented layout.
 *
 * Android's density is designed to turn device-independent mobile widgets into large physical
 * touch targets. Passing the S24 Ultra's 450 DPI straight through makes Blender's already dense
 * desktop interface about 4.7 times larger than its baseline and causes whole editors and menus
 * to be clipped. Use a compact but still readable default and keep a system-property override for
 * device testing: `setprop debug.blender.uidpi 160`.
 *
 * Phone screens are physically smaller than the tablets the 160 DPI default was tuned on, so
 * a phone benefits from slightly denser UI; the tier decides which of the two to use.
 */
inline uint32_t GHOST_android_ui_dpi()
{
  static const uint32_t dpi = []() -> uint32_t {
    const int32_t v = GHOST_android_prop_int("debug.blender.uidpi", -1);
    if (v >= 96 && v <= 320) {
      return uint32_t(v);
    }
    return GHOST_android_performance_tier() == 1 ? 176 : 160;
  }();
  return dpi;
}

/**
 * Swapchain image count for the window context. 2 on constrained devices trades one
 * frame of latency for lower GPU memory and less backing-buffer pressure; the frame
 * data (per-frame fences/semaphores) follows the same count.
 */
inline uint32_t GHOST_android_swapchain_image_count()
{
  return GHOST_android_is_low_memory_device() ? 2 : 3;
}

/**
 * Long-press duration (ms) that turns a still finger into a right-click.
 * Shorter on tier 1 where a slower reaction to a still finger reads as sluggishness;
 * the default 500 ms matches Android's own long-press timeout for familiarity.
 */
inline uint32_t GHOST_android_long_press_ms()
{
  return uint32_t(GHOST_android_prop_int("debug.blender.longpress", 500));
}

/**
 * Whether soft keyboard pop/hide should be suppressed entirely. A user with an
 * external keyboard attached on a tier 3 tablet does not want the IME coming up;
 * BlenderActivity already checks, and this adds a device-level kill switch.
 */
inline bool GHOST_android_disable_soft_keyboard()
{
  return GHOST_android_prop_int("debug.blender.nokeypad", 0) != 0;
}

/**
 * Target frame pacing mode:
 *   0 = immediate (uncapped, highest power draw; testing only)
 *   1 = fifo (vsync-locked, default; battery-friendly)
 *   2 = mailbox (uncapped but tear-free, where supported)
 * Default is FIFO on every tier: on mobile SoCs, rendering faster than the panel
 * is heat and battery for nothing.
 */
inline int32_t GHOST_android_frame_pacing()
{
  return GHOST_android_prop_int("debug.blender.pacing", 1);
}

/**
 * Map a display-space input coordinate into the (possibly downscaled) window buffer space
 * that Blender renders and hit-tests in.
 */
inline float ghost_android_scale_input(float value)
{
  const uint32_t divisor = GHOST_android_render_scale_divisor();
  return divisor > 1 ? value / float(divisor) : value;
}

#endif /* __ANDROID__ */
