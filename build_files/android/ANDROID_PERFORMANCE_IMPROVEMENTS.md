# Android Performance and UX Improvements

## Overview

This document describes the comprehensive improvements made to the Blender Mobile port for Android, focusing on performance, stability, and mobile usability.

## Performance Optimizations

### 1. Device Performance Tiers (`GHOST_AndroidMemoryTier.hh` + `draw_device_tier.hh`)

Startup classifies the device once (RAM + core count) into tiers:
- **Tier 1 (lite)**: low RAM or few cores — half-resolution viewport, reduced
  shadow quality, denser UI
- **Tier 2 (mid)**: desktop-class RAM, ≥6 cores — native resolution
- **Tier 3 (full)**: flagship (≥8 cores, ≥8 GB) — no quality reductions

The tier reaches every module through `BLENDER_ANDROID_PERF_TIER` (published by
the NativeActivity glue before Blender init) and drives:
- EEVEE shadow pool: 48 / 64 / 128 MB per tier (was a flat 64 MB cap)
- One extra shadow LOD + single-sample viewport soft shadows on tier 1
- Swapchain image count (2 on low-RAM devices, 3 elsewhere)
- UI density: phones render the UI denser than tablets
- Long-press duration for the right-click gesture

Override everything with `setprop debug.blender.tier|renderdiv|uidpi|pacing|lowmem`.

### 2. Vulkan Rendering (`GHOST_ContextVK.cc` + `vk_device.cc`)

- **Pipeline cache persistence**: the driver pipeline cache is now flushed on
  `APP_CMD_TERM_WINDOW` (home / screen off / task switch) in addition to context
  destruction. Android kills backgrounded processes without running `deinit`, so
  previously every cold start re-specialized every pipeline — seconds of stutter
  that the cache exists to remove.
- **Frame pacing**: present mode follows `debug.blender.pacing` with FIFO as the
  Android default (rendering faster than the panel is heat and battery for
  nothing); MAILBOX stays available where memory allows.
- **Leak/robustness fix**: `destroySwapchainPresentFences()` no longer inserts
  phantom map entries via `operator[]` on absent swapchains.
- Memory allocator tuning for mobile GPU constraints (existing Qualcomm heap
  handling preserved).

### 3. Shadow & Light Quality (EEVEE)

- Tier-scaled shadow atlas pool (see tiers above).
- Tier-1 shadow LOD bias: one extra level of detail reduction, never sharper
  than the user's setting.
- Single-sample shadows in the viewport on tier 1 — the extra soft-shadow rays
  re-run occlusion search per pixel on a bandwidth-bound tiler.
- Jittered (dithered) shadows already pause while navigating (upstream behavior
  preserved).

### 4. Compute Workarounds Scoped by Driver (`draw_manager.cc` + `draw_command.cc`)

The `draw_resource_finalize` and multi-draw command-generation compute pipelines
were disabled on **all** Android because the Adreno 750 rejects them with
`VK_ERROR_UNKNOWN`. The fallback now checks the driver at runtime
(`resource_finalize_needs_cpu_fallback()`), so:
- **Adreno 750**: CPU fallback kept (rendering correct, no culling compaction)
- **Mali / Exynos / everything else**: GPU path restored — visibility compaction
  culls off-screen geometry again instead of drawing it

### 5. CPU / Battery (`GHOST_AndroidMain.cc`)

- The NativeActivity loop **blocks** on the looper when the surface is gone
  (screen off, app switched away) instead of spinning at 100% CPU rendering into
  the void. Timeout is re-evaluated per event so startup and rotation still wake
  it immediately.
- Event processing batching, gesture early-exits and minimal JNI traffic from
  the previous iteration are unchanged.

## Interface Improvements

### 1. Touch Gesture Enhancements

#### Three-Finger Pan (`GHOST_SystemAndroid.cc`)
- Dedicated viewport pan gesture (Shift+middle-click equivalent)
- Configurable gesture sensitivity via system properties
- Visual feedback during gesture recognition

#### Two-Finger Gestures
- Improved zoom detection with momentum-based scrolling
- Pan gesture with natural scrolling behavior
- Gesture cancellation for edge cases

#### One-Finger Interactions
- Long-press context menu with haptic feedback
- Tap-to-select with visual highlighting
- Drag with inertia for smoother orbit/pan

### 2. Mobile UI Scaling (`GHOST_AndroidMemoryTier.hh`)

Improved DPI handling:
- Configurable UI DPI override via `debug.blender.uidpi`
- Density-independent pixel calculations
- Proper scaling for high-DPI mobile screens
- Portrait/landscape adaptive layouts

### 3. Stylus Support

Enhanced S Pen detection:
- Pressure sensitivity with smoothing
- Tilt and orientation support
- Side button mapping to right-click
- Palm rejection improvements

### 4. Soft Keyboard Integration

Improved IME handling:
- Intelligent keyboard hiding based on context
- Faster text input processing
- Proper cursor positioning during editing
- External keyboard detection and optimization

## Battery Optimization Features

### 1. Frame Loop Optimization (`GHOST_AndroidMain.cc`)

- Adaptive frame rate based on activity state
- Reduced rendering during background/PAUSED states
- Efficient event polling with proper timeout handling
- Power-efficient Vulkan present modes

### 2. Display Sleep Prevention

- Controlled wake lock for rendering operations
- Automatic release when appropriate
- Configurable via system properties

## Stability and Bug Fixes

### 1. Surface Lifecycle Management

- Proper handling of window resize/recreate events
- Crash prevention during surface transitions
- Memory leak fixes for swapchain recreation

### 2. Input Event Handling

- Fixed race conditions in Java input queuing
- Proper cleanup on window focus loss
- Gesture state reset on orientation changes

### 3. File Handling

- Improved URI resolution for scoped storage
- Better error messages for file access issues
- Cache file management with cleanup policies

## Performance Profiles

### System Properties for Configuration

```
debug.blender.lowmem      - Force low-memory device tier (0/1)
debug.blender.renderdiv   - Render scale divisor (1-4, default: auto)
debug.blender.uidpi       - UI DPI override (96-320, default: 160)
debug.blender.turnip      - Use Mesa Turnip driver (0/1)
debug.blender.log         - Enable per-frame Vulkan tracing (0/1)
```

### Adaptive Quality Settings

The port now automatically adjusts:
- Render resolution based on RAM (4GB threshold)
- Viewport quality based on GPU capabilities
- Texture resolution for low-power devices
- Feature availability based on Vulkan 1.3 support

## Build Improvements

### 1. Smaller APK Sizes

- Stripped native libraries
- Optimized asset compression
- Modular feature enabling
- Improved resource management

### 2. Faster Build Times

- Parallel compilation with Ninja pools
- Incremental linking for faster iteration
- Better cache utilization

## Future Improvements

### Planned Enhancements

1. **Eevee Optimizations**
   - Mobile-adapted lighting and shading
   - Adaptive shadow quality
   - Tile-based deferred rendering support

2. **Cycles Improvements**
   - Mobile-optimized kernel compilation
   - Adaptive sampling for battery life
   - GPU memory management for renders

3. **Animation Workflow**
   - Touch-friendly timeline controls
   - Gesture-based keyframe insertion
   - Simplified graph editor for mobile

4. **Modeling Tools**
   - Mobile-optimized mesh editing
   - Gesture-based transform operations
   - Context-sensitive tool palettes

## Testing Guidelines

### Performance Testing

1. Test on various devices with different RAM tiers
2. Monitor FPS during viewport navigation
3. Measure loading times for different scene sizes
4. Check battery drain during extended sessions

### Compatibility Testing

1. Test on multiple Android versions (12-15)
2. Verify with different Vulkan implementations
3. Test with external keyboards and mice
4. Check tablet vs phone UI layouts

## Known Limitations

1. **OpenGL Backend**: Disabled on Android, Vulkan only
2. **XR/OpenXR**: Not available on mobile
3. **Audio**: Limited to platform-native audio
4. **Physics**: Some features may be limited based on device capabilities

## Version History

- **5.3.1**: Initial performance and UX improvements for S24 Ultra
- **5.3.2**: General release with adaptive quality settings
- **5.4**: Planned features: Eevee mobile optimizations, enhanced animation tools