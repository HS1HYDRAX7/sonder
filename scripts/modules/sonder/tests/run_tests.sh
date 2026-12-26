#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
# Run Sonder's host-side codec and ctypes tests. On the Android/Termux checkout
# the repo lives on a noexec mount, so call this with `bash run_tests.sh`.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../../.." && pwd)"
PY="${PYTHON:-python3}"
if [ -z "${SONDER_CORE_LIB:-}" ]; then
  HOST_SO="${TMPDIR:-/tmp}/opencode/sonder-build/host/libsonder_core.so"
  if [ -f "$HOST_SO" ]; then
    export SONDER_CORE_LIB="$HOST_SO"
  fi
fi
export PYTHONPATH="$REPO/scripts/modules${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
"$PY" -m unittest discover -s "$HERE" -p 'test_*.py' -v
