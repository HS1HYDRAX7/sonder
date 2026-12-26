# Debugging the Android port on a device

Method distilled from the sessions that brought the port up. One rule governs it
all: **measure, do not reason.** Every crash diagnosed purely by reading code
produced a wrong answer here; every crash that was instrumented gave the answer
in one build.

## 1. The crash log is already on the device

Do not ask anyone to reproduce it while you watch. Android keeps native crashes
in a dedicated buffer that survives the process:

```bash
adb -s "$SERIAL" logcat -d -b crash
```

`logcat -d` alone will **not** show it — the crash buffer is separate. Read these
three lines first:

```
signal 11 (SIGSEGV), code 2 (SEGV_ACCERR), fault addr 0x... (write)
Process uptime: 10s
#01 pc ... libblender.so (blender::ui::text_clip_middle_ex(...)+412)
```

- `(write)` vs `(read)` narrows it to a store or a load.
- `Process uptime` says whether it died during startup or during use. Two crashes
  at the same short uptime means it relaunched into a bad state and is looping —
  the state is the bug, not the action.
- A bare address at `#00` with a named `#01` means `#00` is static or inlined;
  start reading at the named frame.

Do not build a theory on the ARM64 registers. In optimized code they belong to
whatever the compiler last put there. They are a hint about *which* value is
wrong, not evidence about *which line*.

## 2. Reproduce it yourself

Injected input is faster than a round trip to a user and makes the reproduction
repeatable:

```bash
adb -s "$SERIAL" shell input tap 324 1290
adb -s "$SERIAL" shell input swipe 150 600 150 300 700    # x1 y1 x2 y2 ms
adb -s "$SERIAL" shell input stylus swipe 150 600 150 300 700
```

Take a screenshot and read the coordinates off it; crop rather than scale so the
pixels stay real:

```bash
adb -s "$SERIAL" exec-out screencap -p > shot.png
ffmpeg -i shot.png -vf "crop=800:420:0:130" -y crop.png
```

**Orientation is a variable, and it is settable.** Some crashes only ever happen
in portrait, because a narrow panel reaches a case a wide one never does:

```bash
adb shell settings get system accelerometer_rotation   # save first
adb shell settings put system accelerometer_rotation 0
adb shell settings put system user_rotation 0          # 0 = portrait
```

Restore both when finished — it is the user's phone. And when a run says "cannot
reproduce", treat it as a result: the trigger is a condition you have not set
yet (orientation, restored session, preference, window size).

## 3. Instrument without wasting a build

Blender's CLOG cannot be enabled on Android (no argv), so log directly:

```cpp
#ifdef __ANDROID__
#  include <android/log.h>
#  define BLDBG(...) __android_log_print(ANDROID_LOG_INFO, "BLDBG", __VA_ARGS__)
#endif
```

```bash
adb logcat -c && adb logcat -d -s BLDBG | head -60
```

Instrument every branch of the hypothesis at once, then remove it before
committing. Check what is in the foreground before trusting a screenshot —
`adb shell dumpsys window | grep mCurrentFocus` — and confirm the process
survived startup:

```bash
adb shell 'for i in 1 2 3 4 5 6; do sleep 2; pidof org.blender.blender; done'
```

## 4. "It built, installed, and nothing changed"

Each of these has actually happened. Work down the list before re-reading code:

| Symptom | Check |
| --- | --- |
| A Python/keymap/asset edit has no effect, C++ edits do | The fast build path swaps `libblender.so` only. Rebuild with `--repackage`. |
| Even a repackaged payload has no effect | The device kept the old extraction. Check `[apk] runtime revision:` changed in the build log; worst case `adb shell pm clear org.blender.blender` (erases user config — ask first). |
| Version/DNA change: app dies before the first log line, nothing in `logcat -b crash` | Host codegen tools are stale. Rebuild with `--reconfigure` and confirm `makesdna`/`makesrna` timestamps moved. |
| cmake complains about a missing `LIBDIR` | `BUILD_BASE` points at the wrong tree; pass `--build-base DIR`. |
| The build "succeeded" but produced nothing | Verify the object file was really recompiled: `find $BUILD_BASE/build_android_full -name 'YOURFILE.cc.o' -newermt '-10 minutes'`, and inspect the packaged payload: `unzip -p .../blender_runtime.zip scripts/path.py \| grep 'your change'`. |

When a build stops launching with no diagnostic at all, install the previous
archived APK first. If that one runs, the regression is in the change, not the
device.
