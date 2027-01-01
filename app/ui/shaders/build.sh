#!/usr/bin/env bash
# Compiles the shaders. Only needed after changing a .frag file; the results are in the repo.
# qsb comes with qt6-qtshadertools-devel (Fedora) or qt6-shader-baker (Debian, Ubuntu).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
qsb="$(command -v qsb || command -v qsb-qt6 || echo /usr/lib/qt6/bin/qsb)"
for f in *.frag; do
    "$qsb" --glsl "100 es,120,150" --hlsl 50 --msl 12 -o "$f.qsb" "$f"
done
