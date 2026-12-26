/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup draw
 *
 * Device performance tier for scaling render quality on Android.
 *
 * The classification itself lives in GHOST (intern/ghost/intern/GHOST_AndroidMemoryTier.hh)
 * and reaches this module through the environment: the NativeActivity glue publishes
 * BLENDER_ANDROID_PERF_TIER before Blender initializes. Draw cannot include GHOST's
 * private headers (wrong dependency direction), so the tier travels the same way
 * BLENDER_ANDROID_DEVICE reaches the Python side.
 *
 *   0/absent = unknown, treated as desktop (no quality reductions)
 *   1 = lite   : low RAM or few cores
 *   2 = mid    : desktop-class RAM, >= 6 cores
 *   3 = full   : flagship (>= 8 cores, >= 8 GB)
 */

#pragma once

#include "BLI_path_utils.hh"
#include "GPU_platform.hh"

namespace blender::draw {

inline int device_perf_tier()
{
#ifdef __ANDROID__
  static const int tier = []() {
    const char *value = BLI_getenv("BLENDER_ANDROID_PERF_TIER");
    if (value == nullptr || value[0] == '\0') {
      return 0;
    }
    /* strtol without pulling <cstdlib> into every includer; the value is a one
     * digit written by the glue. */
    const int parsed = value[0] - '0';
    if (parsed < 0 || parsed > 3 || value[1] != '\0') {
      return 0;
    }
    return parsed;
  }();
  return tier;
#else
  return 0;
#endif
}

/** True on a tier where render quality defaults should be reduced. */
inline bool device_is_quality_constrained()
{
  return device_perf_tier() == 1;
}

/**
 * True when the resource-finalize and multi-draw command-generation compute
 * pipelines must be avoided and their work done on the CPU.
 *
 * The Qualcomm Adreno 750 Android driver rejects both pipelines with
 * VK_ERROR_UNKNOWN, so the fallback exists. It was scoped to all of Android,
 * which made every Mali and Exynos device -- including this port's documented
 * target, the Galaxy Tab S8 FE -- pay the CPU path and lose visibility
 * compaction for a driver they do not run. The check is runtime rather than
 * build-time so one binary serves every device.
 */
inline bool resource_finalize_needs_cpu_fallback()
{
#ifdef __ANDROID__
  return GPU_type_matches_ex(
      GPU_DEVICE_QUALCOMM, GPU_OS_ANY, GPU_DRIVER_OFFICIAL, GPU_BACKEND_VULKAN);
#else
  return false;
#endif
}

}  // namespace blender::draw
