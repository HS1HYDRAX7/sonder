#!/usr/bin/env bash
# Build and run the native Sonder physics host tests.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="${TMPDIR:-/tmp}/sonder-physics-tests"
mkdir -p "$out"
g++ -std=c++17 -O2 -Wall -Wextra "$here/../sonder_physics.cc" "$here/sonder_physics_tests.cc" -o "$out/sonder_physics_tests"
"$out/sonder_physics_tests"
